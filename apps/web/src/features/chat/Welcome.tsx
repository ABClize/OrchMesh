import { TextReveal } from "@/components/ui/text-reveal";

export function Welcome() {
  return (
    <div className="chat-welcome">
      <TextReveal
        as="h1"
        text="今天想完成什么？"
        by="char"
        stagger={25}
        duration={500}
      />
      <p>直接和默认助手对话，也可以在智能体库选择或创建专用助手。</p>
    </div>
  );
}

export const suggestions = [
  {
    title: "分析问题",
    prompt: "请分析以下问题，列出可能的原因，并按优先顺序给出验证方法。\n\n",
  },
  {
    title: "梳理文件",
    prompt:
      "请阅读本次附件，逐份概括要点，标出需要核实的内容。请勿修改原文件。如果没有收到附件，请提醒我添加文件。",
  },
  {
    title: "制定计划",
    prompt: "请把以下目标拆成可执行的步骤，按顺序说明每一步的完成标准。\n\n",
  },
];
