import { strict as assert } from "node:assert"
import { execFileSync } from "node:child_process"
import { readFileSync, readdirSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import ts from "typescript"

const root = fileURLToPath(new URL("../", import.meta.url))
const script = /\.(?:[jt]sx?|mjs)$/

function inspect(name, text) {
  const tree = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true)
  if (tree.parseDiagnostics.length) throw Error("Синтаксис файла " + name)
  function check(node) {
    if (node.kind === ts.SyntaxKind.JsxText) return
    const leading = ts.getLeadingCommentRanges(text, node.pos)
    const trailing = ts.getTrailingCommentRanges(text, node.end)
    if (leading?.length || trailing?.length) throw Error("Комментарий в " + name)
    for (const child of node.getChildren(tree)) check(child)
  }
  check(tree)
}

function worktree(folder) {
  for (const item of readdirSync(join(root, folder), { withFileTypes: true })) {
    const name = join(folder, item.name)
    if (item.isDirectory() && folder !== "web") worktree(name)
    if (item.isFile() && script.test(name)) inspect(name, readFileSync(join(root, name), "utf8"))
  }
}

const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8", maxBuffer: 2000000 })

function history() {
  const seen = new Set()
  for (const rev of git("rev-list", "--all").trim().split("\n").filter(Boolean)) {
    const entries = git("ls-tree", "-rz", rev, "--", "web")
    for (const row of entries.split("\0")) {
      const [meta, name] = row.split("\t")
      if (!name || !script.test(name)) continue
      const oid = meta.split(" ")[2]
      const key = oid + " " + name
      if (seen.has(key)) continue
      inspect(name, git("cat-file", "blob", oid))
      seen.add(key)
    }
  }
  console.log("Проверено версий JS и TS", seen.size)
}

function index() {
  const paths = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", "--", "web")
  for (const name of paths.split("\0").filter((file) => script.test(file))) {
    inspect(name, git("show", ":" + name))
  }
}

if (process.argv.includes("--index")) index()
else if (process.argv.includes("--history")) history()
else {
  for (const invalid of [
    "// title\nx()",
    "let a = /* test */ 2",
    "let a=1 // sample",
    "<div>{/* test */}</div>",
    "export { /* x */ value }",
    "/** x */",
  ]) {
    assert.throws(() => inspect("case.tsx", invalid), /Комментарий/)
  }
  inspect("case.tsx", 'const url="https://example.org"\nconst page = <span title="/*">Текст</span>')
  for (const folder of ["web", "web/src", "web/tests", "web/public"]) worktree(folder)
}
