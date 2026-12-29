// Offline adapter boundary only. Both the catalog and session are fixtures.
import { pathToFileURL } from "node:url"
import { resolve } from "node:path"
const adapter = pathToFileURL(resolve(process.argv[2]))
const { QoderAdapter } = await import(adapter)
const { compileTools, normalizeMessages, toolProtocol, digest } =
  await import(new URL("../core/protocol.ts", adapter))
let raw = ""
for await (const chunk of process.stdin) raw += chunk
const input = JSON.parse(raw)
const { messages } = normalizeMessages(input.messages)
const protocol = toolProtocol(compileTools(input.tools), input.tool_choice)
const transcript = []
const client = {
  async models() { return [{ id: "fixture" }] },
  async openSession() {
    return {
      async run(content, emit) {
        transcript.push(content[0].text)
        emit({ type: "assistant", message: { content: [{ type: "text", text: "fixture" }] } })
        return { subtype: "success" }
      },
      async close() {},
    }
  },
}
const backend = new QoderAdapter(client)
for (const repair of [false, true]) {
  await backend.complete("fixture", [
    { role: "system", content: protocol.prefixInstruction },
    ...messages,
    { role: "system", content: protocol.instruction },
  ], undefined, {
    responseProtocol: {
      ...protocol, repair,
      contextOpen: "<gateway_context_" + digest(protocol.prefixInstruction).slice(0, 12) + ">",
    },
  })
}
// Return only markers common to both attempts. Text is a serialized conversation,
// not a native system message. The probe inspects the two independently.
process.stdout.write(JSON.stringify({ serialized: transcript }))
