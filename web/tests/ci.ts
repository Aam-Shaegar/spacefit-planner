import type { Reporter, TestCase, TestResult } from "@playwright/test/reporter"
import { basename } from "node:path"

export default class Failures implements Reporter {
  onTestEnd(test: TestCase, result: TestResult) {
    if (result.status === "passed" || result.status === "skipped") return
    const location = result.error?.location || test.location
    const name = basename(location.file)
    if (!/^[a-zA-Z0-9._-]+$/.test(name)) return
    console.log(
      "::error file=web/tests/" +
        name +
        ",line=" +
        location.line +
        "::" +
        result.status +
        " " +
        test.title,
    )
  }
}
