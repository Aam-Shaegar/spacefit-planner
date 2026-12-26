import { readFileSync, writeFileSync } from "node:fs"
import { join } from "node:path"

const packages = ["@fontsource-variable/onest", "lucide-react", "react", "react-dom", "scheduler"]
const notices = packages.map((name) => {
  const root = join("node_modules", name)
  const { version } = JSON.parse(readFileSync(join(root, "package.json"), "utf8"))
  return name + " " + version + "\n\n" + readFileSync(join(root, "LICENSE"), "utf8").trim()
})
writeFileSync("dist/third-party.txt", notices.join("\n\n") + "\n")
