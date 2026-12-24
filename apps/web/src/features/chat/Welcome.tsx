import { TextReveal } from "@/components/ui/text-reveal";
import "./welcome.css";

export function ChatIntro({
  name,
  greeting = "你好，我是",
  description,
  caption,
}: {
  name: string;
  greeting?: string;
  description: string;
  caption: string;
}) {
  return (
    <div className="chat-start-intro">
      <div className="chat-start-caption">
        <span>OrchMesh</span> {caption}
      </div>
      <h1>
        <TextReveal
          as="span"
          text={greeting}
          by="char"
          stagger={25}
          duration={500}
        />
        <TextReveal
          as="span"
          className="text-primary"
          text={name}
          by="char"
          stagger={Math.min(25, 350 / name.length)}
          delay={125}
          duration={500}
        />
      </h1>
      {description && <p>{description}</p>}
    </div>
  );
}

export function CreatorWelcome({ agent }: { agent: boolean }) {
  return (
    <div className="chat-start">
      <ChatIntro
        greeting="创建"
        name={agent ? "智能体" : "技能"}
        caption={agent ? "智能体库" : "技能库"}
        description={
          agent
            ? "描述它要做的工作，给一个输入和期望结果。草稿保存后，你可以先试运行，再决定是否发布。"
            : "描述需要复用的工作步骤和一份具体示例。"
        }
      />
    </div>
  );
}

export function Welcome() {
  return (
    <div className="chat-start">
      <ChatIntro
        name="你的工作助手"
        caption="智能体工作空间"
        description="直接告诉我你想做什么，也可以在智能体库选择或创建专用助手。"
      />
    </div>
  );
}
