// Standalone, opt-in offline converter. No gateway process, model call or config read.
import { pathToFileURL } from "node:url"
import { resolve } from "node:path"
const modulePath = resolve(process.argv[2])
const { applyLobsterAIOfficialSystemPrompt } = await import(pathToFileURL(modulePath))
let raw = ""
for await (const chunk of process.stdin) raw += chunk
process.stdout.write(JSON.stringify(applyLobsterAIOfficialSystemPrompt(JSON.parse(raw), "compose")))
