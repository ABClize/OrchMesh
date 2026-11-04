import {
  LexicalComposerInput,
  type DirectiveChipProps,
  type LexicalComposerInputProps,
} from "@assistant-ui/react-lexical";
import {
  defaultDirectiveFormatter,
  useAui,
  useAuiState,
  type TextMessagePartComponent,
} from "@assistant-ui/react";
import { EntityIcon } from "@/components/entity-icon";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useEffect } from "react";
import { useCapabilities } from "./capabilities";
import { referencedSkill, skillSegments } from "./skillTokens";
import { splitQuotedPrompt } from "./quotes";
import { QuoteBlock } from "@/components/assistant-ui/elements/quote.aui";

export function SkillToken({ name }: { name: string }) {
  return (
    <span
      data-skill-name={name}
      title={`技能：${name}`}
      className="mx-0.5 inline-flex items-center gap-1 rounded-md border border-[color-mix(in_oklab,var(--entity-skill)_22%,transparent)] bg-[color-mix(in_oklab,var(--entity-skill)_10%,transparent)] px-1.5 py-0.5 align-baseline text-sm font-medium text-(--entity-skill)"
    >
      <EntityIcon kind="skill" size={14} />
      {name}
    </span>
  );
}
function DirectiveChip({ label, directiveType }: DirectiveChipProps) {
  return directiveType === "skill" ? (
    <SkillToken name={label} />
  ) : (
    <span>{label}</span>
  );
}
function FocusWhenReady({ autoFocus }: { autoFocus: boolean }) {
  const [editor] = useLexicalComposerContext();
  useEffect(() => {
    if (!autoFocus) return;
    const frame = requestAnimationFrame(() => {
      if (editor.isEditable()) editor.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [editor, autoFocus]);
  return null;
}
export function SkillInput(props: LexicalComposerInputProps) {
  const aui = useAui();
  const disabled = useAuiState((s) => s.thread.isDisabled);
  return (
    <LexicalComposerInput
      {...props}
      autoFocus={props.autoFocus && !disabled}
      directiveChip={DirectiveChip}
      onPasteCapture={(event) => {
        props.onPasteCapture?.(event);
        if (
          event.defaultPrevented ||
          disabled ||
          !aui.thread.getState().capabilities.attachments
        )
          return;
        const files = Array.from(event.clipboardData.files);
        if (!files.length) return;
        event.preventDefault();
        for (const file of files)
          void aui.composer.addAttachment(file).catch(() => {});
      }}
    >
      <FocusWhenReady autoFocus={!!props.autoFocus && !disabled} />
      {props.children}
    </LexicalComposerInput>
  );
}

export const UserSkillText: TextMessagePartComponent = ({ text }) => {
  const parsed = splitQuotedPrompt(text);
  if (parsed.quote !== undefined)
    return (
      <div className="flex flex-col gap-2">
        <QuoteBlock.Root>
          <QuoteBlock.Icon />
          <QuoteBlock.Text>{parsed.quote}</QuoteBlock.Text>
        </QuoteBlock.Root>
        <UserText text={parsed.text} />
      </div>
    );
  return <UserText text={text} />;
};

function UserText({ text }: { text: string }) {
  const choices = useCapabilities()?.choices?.skills ?? [];
  const names = new Set(choices.map((skill) => skill.name));
  return (
    <span className="whitespace-pre-wrap">
      {skillSegments(text).flatMap((segment, index) => {
        if (segment.kind !== "text") {
          try {
            const skill = referencedSkill(segment);
            if (skill) return <SkillToken key={index} name={skill.name} />;
          } catch {
            /* Malformed historical text remains visible. */
          }
          return (
            <span key={index}>
              {defaultDirectiveFormatter.serialize({
                type: segment.type,
                id: segment.id,
                label: segment.label,
              })}
            </span>
          );
        }
        return segment.text
          .split(/((?:^|\s)\/[a-z0-9]+(?:-[a-z0-9]+)*(?=\s|$))/g)
          .map((part, partIndex) => {
            const match = /^(\s*)\/([a-z0-9]+(?:-[a-z0-9]+)*)$/.exec(part);
            return match && names.has(match[2]) ? (
              <span key={`${index}:${partIndex}`}>
                {match[1]}
                <SkillToken name={match[2]} />
              </span>
            ) : (
              part
            );
          });
      })}
    </span>
  );
}
