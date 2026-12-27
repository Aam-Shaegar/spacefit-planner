from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class Network:
    incoming: np.ndarray
    shift: np.ndarray
    outgoing: np.ndarray
    bias: np.ndarray

    def forward(self, features: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        hidden = np.tanh(features @ self.incoming + self.shift)
        logits = hidden @ self.outgoing + self.bias
        exponent = np.exp(logits - logits.max(axis=1, keepdims=True))
        return hidden, exponent / exponent.sum(axis=1, keepdims=True)

    def predict(self, features: np.ndarray) -> np.ndarray:
        if len(features) <= 16384:
            return self.forward(features)[1]
        return np.concatenate(
            [self.forward(features[i : i + 16384])[1] for i in range(0, len(features), 16384)]
        )

    def arrays(self) -> tuple[np.ndarray, ...]:
        return self.incoming, self.shift, self.outgoing, self.bias


@dataclass(frozen=True)
class Weights:
    wall: Network
    opening: Network
    digit: Network
    wall_cut: float
    opening_cut: float
    digit_cut: float
    version: str
    artifact: str | None = None

    def save(self, path: Path) -> str:
        arrays = {}
        for name, model in (("wall", self.wall), ("opening", self.opening), ("digit", self.digit)):
            for i, array in enumerate(model.arrays()):
                arrays[f"{name}_{i}"] = array
        np.savez(
            path,
            allow_pickle=False,
            **arrays,
            thresholds=np.array([self.wall_cut, self.opening_cut, self.digit_cut]),
            version=self.version,
            features=2,
        )
        return sha256(path.read_bytes()).hexdigest()

    @classmethod
    def load(cls, path: Path, expected: str) -> "Weights":
        if path.stat().st_size > 4 * 1024**2 or sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("Нарушена целостность весов")
        with np.load(path, allow_pickle=False) as arrays:
            if int(arrays["features"]) != 2:
                raise ValueError("Несовместимая версия признаков")
            nets = []
            for name, size, outputs in (
                ("wall", 12, 2),
                ("opening", 10, 3),
                ("digit", 16 * 12, 11),
            ):
                params = [arrays[f"{name}_{i}"] for i in range(4)]
                hidden = len(params[1])
                shapes = [(size, hidden), (hidden,), (hidden, outputs), (outputs,)]
                if not 1 <= hidden <= 256 or any(
                    arr.shape != shape or arr.dtype != np.float32 or not np.isfinite(arr).all()
                    for arr, shape in zip(params, shapes, strict=True)
                ):
                    raise ValueError("Проверьте форму и значения параметров")
                nets.append(Network(*params))
            limits = arrays["thresholds"]
            if limits.shape != (3,) or not np.all((limits > 0) & (limits < 1)):
                raise ValueError("Недопустимый порог")
            return cls(
                nets[0],
                nets[1],
                nets[2],
                float(limits[0]),
                float(limits[1]),
                float(limits[2]),
                str(arrays["version"]),
                expected,
            )
