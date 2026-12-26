import { createRoot } from "react-dom/client"
import { useState } from "react"
import {
  ConfirmDimensions,
  dimensionsReviewed,
  LineOverlay,
  type Choices,
  type Extraction,
} from "../src/Dimensions"
import "../src/style.css"
import "../src/dialogs.css"
const result: Extraction = {
  widthPx: 600,
  heightPx: 260,
  version: "control",
  method: "scan",
  rooms: [],
  warnings: [],
  openings: [],
  lines: [
    { id: "A", start: [60, 80], end: [480, 80], confidence: 0.95 },
    { id: "B", start: [100, 180], end: [490, 180], confidence: 0.94 },
  ],
  labels: [
    { id: "length", text: "3,4", center: [280, 135], lineIds: ["A", "B"], unit: "m", confidence: 0.92 },
  ],
}
function Example() {
  const [choices, update] = useState<Choices>({})
  return (
    <div className="form">
      <LineOverlay result={result} choices={choices} />
      <ConfirmDimensions result={result} choices={choices} update={update} />
      <button disabled={!dimensionsReviewed(result, choices)}>Принять привязку</button>
    </div>
  )
}
createRoot(document.querySelector("main")!).render(<Example />)
