import { createMessage } from "@deepseek-ai/dsh-llm";
import SystemPrompt, { renderPrompt } from "@deepseek-ai/dsh-system-prompt";

// Each worker binds a complete, fresh set of instructions. Carrying an old
// catalog, memory or tool policy forward as system text and appending a user
// reminder would leave the old instructions in the higher-priority role.
export default class TaskPrompt extends SystemPrompt {
  async assemble(context) {
    const assembly = await super.assemble(context);
    const session = context?.session;
    if (!session) return assembly;
    return {
      ...assembly,
      systemUpdates(retry) {
        const updates = assembly.systemUpdates(retry);
        if (retry || updates.some((u) => u.intent.surfaceOp !== "append"))
          return updates;
        const [head, ...rest] = session.surface.systemNodes;
        if (!head) return updates;
        const previous = session
          .readonlyView()
          .getState("systemSections")?.value;
        const active = assembly.sections.filter((s) => !s.retire);
        const names = new Set(active.map((s) => s.name));
        if (
          !updates.length &&
          !previous?.sections.some((old) => !names.has(old.name))
        )
          return updates;

        // DSH appends these replacements to its log. Only the model-facing
        // surface changes. Preserve the original event ranges for forks.
        const content = [];
        const sections = [];
        for (const section of active) {
          const text = renderPrompt({ ...assembly, sections: [section] });
          if (!text) continue;
          sections.push({
            name: section.name,
            order: section.order,
            state: "active",
            contentIndex: content.length,
          });
          content.push({ type: "text", text });
        }
        return [
          ...rest
            .filter((n) => !n.isEmpty)
            .map((n) => replace(n.seq, [], { sections: [] })),
          replace(head.seq, content, {
            sections,
            reset: true,
            ...(active.some((s) => s.complete) ? { complete: true } : {}),
          }),
        ];
      },
    };
  }
}

function replace(seq, content, source) {
  return {
    message: createMessage({
      role: "system",
      content,
      source: { kind: "system-prompt", ...source },
    }),
    intent: {
      surfaceOp: { op: "replace", startSeq: seq, endSeq: seq },
      sourceEventSeqs: [seq],
    },
  };
}
