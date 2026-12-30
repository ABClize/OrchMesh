import { SkillExamples } from "./SkillExamples";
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
            ? "想让它帮谁做什么？比如每周读一份项目周报，列出延期的任务和负责人。给一份输入和你想看到的结果，保存后就能试跑。"
            : "平时有哪些事你总要重复做？比如每次开完会，把记录整理成待办，列出负责人和截止日期。说说你平时怎么做，也可以上传一份整理好的样本。草稿保存在「我的技能」，只有你能看到。"
        }
      />
    </div>
  );
}

export function Welcome({ suggest = false }: { suggest?: boolean } = {}) {
  return (
    <div className="chat-start">
      <ChatIntro
        name="你的工作助手"
        caption="智能体工作空间"
        description="直接告诉我你想做什么，也可以在智能体库选择或创建专用助手。"
      />
      {suggest && <SkillExamples />}
    </div>
  );
}
