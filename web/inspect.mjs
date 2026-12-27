import ts from "typescript"
import { readFileSync, readdirSync, statSync } from "node:fs"
import { join } from "node:path"
function check(dir) {
  for (const entry of readdirSync(dir)) {
    const file = join(dir, entry)
    if (statSync(file).isDirectory()) {
      check(file)
      continue
    }
    const value = readFileSync(file, "utf8")
    if (file.endsWith(".css")) {
      if (value.includes("/*")) throw new Error(file)
      continue
    }
    if (!/\.(?:[jt]sx?|mjs)$/.test(file)) continue
    const source = ts.createSourceFile(file, value, ts.ScriptTarget.Latest, true)
    function visit(node) {
      const ranges = [
        ...(ts.getLeadingCommentRanges(value, node.pos) || []),
        ...(ts.getTrailingCommentRanges(value, node.end) || []),
      ]
      if (ranges.length) throw new Error("Комментарий в " + file)
      ts.forEachChild(node, visit)
    }
    visit(source)
  }
}
check("src")
check("tests")
check("public")
