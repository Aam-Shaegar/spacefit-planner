import numpy as np

from recognition.network import Network


def cross_entropy(probabilities: np.ndarray, targets: np.ndarray) -> float:
    chosen = probabilities[np.arange(len(targets)), targets]
    return float(-np.log(np.clip(chosen, 1e-8, 1)).mean())


def fit(
    features: np.ndarray,
    labels: np.ndarray,
    classes: int,
    hidden: int,
    epochs: int,
    rng: np.random.Generator,
) -> tuple[Network, list[float]]:
    if (
        len(features) != len(labels)
        or not np.isfinite(features).all()
        or set(np.unique(labels)) != set(range(classes))
    ):
        raise ValueError("Нет всех классов или нарушена разметка")

    def initial(rows: int, columns: int) -> np.ndarray:
        return rng.normal(0, (2 / (rows + columns)) ** 0.5, (rows, columns)).astype(np.float32)

    model = Network(
        initial(features.shape[1], hidden),
        np.zeros(hidden, np.float32),
        initial(hidden, classes),
        np.zeros(classes, np.float32),
    )
    moments = [np.zeros_like(p) for p in model.arrays()]
    variances = [np.zeros_like(p) for p in model.arrays()]
    history = []
    step = 0
    for _ in range(epochs):
        order = rng.permutation(len(labels))
        loss = 0.0
        for begin in range(0, len(labels), 256):
            step += 1
            batch = order[begin : begin + 256]
            rows, target = features[batch], labels[batch]
            codes, probabilities = model.forward(rows)
            loss += len(batch) * cross_entropy(probabilities, target)
            probabilities[np.arange(len(batch)), target] -= 1
            output = probabilities / len(batch)
            inner = (output @ model.outgoing.T) * (1 - codes**2)
            gradients = (rows.T @ inner, inner.sum(axis=0), codes.T @ output, output.sum(axis=0))
            for parameter, gradient, first, second in zip(
                model.arrays(), gradients, moments, variances, strict=True
            ):
                first *= 0.9
                first += 0.1 * gradient
                second *= 0.999
                second += 0.001 * gradient**2
                parameter -= (
                    0.004 * (first / (1 - 0.9**step)) / (np.sqrt(second / (1 - 0.999**step)) + 1e-8)
                )
        history.append(loss / len(labels))
    return model, history


def calibrate(confidence: np.ndarray, truth: np.ndarray, choices: tuple[float, ...]) -> float:
    def score(threshold: float) -> tuple[float, float]:
        selected = confidence >= threshold
        hits = int((selected & truth).sum())
        return (2 * hits / max(1, int(selected.sum() + truth.sum())), threshold)

    return max(choices, key=score)
