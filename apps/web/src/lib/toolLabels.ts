const collaborationTools = {
  discover_agents: "查找智能体",
  discover_workflows: "查找工作流",
  start_background_workflow: "安排后台工作流",
  list_agent_tasks: "查看协作任务",
  list_background_tasks: "查看后台待办",
  answer_background_question: "转交回答",
  send_background_message: "补充任务要求",
  start_background_task: "安排后台任务",
  start_agent_task: "分派任务",
  reuse_agent_task: "复用已有任务",
  wait_for_tasks: "等待任务完成",
  get_task_result: "等待并领取结果",
};

export const isCollaborationTool = (name: string) =>
  Object.hasOwn(collaborationTools, name);

export const isWaitingTool = (name: string) =>
  [
    "wait_for_tasks",
    "get_task_result",
    "ask_user_question",
    "user_question",
  ].includes(name);

const labels: Readonly<Record<string, string>> = {
  ...collaborationTools,
  run_command: "运行命令",
  search_tools: "查找可用工具",
  load_capability: "加载能力",
  bash: "运行命令",
  pwsh: "运行命令",
  read: "读取文件",
  read_tool_output: "读取工具输出",
  write: "写入文件",
  edit: "修改文件",
  read_image: "查看图片",
  glob: "查找文件",
  grep: "搜索文件内容",
  web_search: "搜索网页",
  web_fetch: "读取网页",
  skill: "使用技能",
  ask_user_question: "询问用户",
  list_mcp_servers: "查看 MCP 连接",
  present: "展示文件",
  collaboration_status: "查看协作进度",
  wait_agent_tasks: "等待任务完成",
  search_knowledge: "搜索知识库",
  remember_preference: "保存个人偏好",
  inspect_skill: "预览技能说明",
  find_skill: "搜索技能市场",
  list_agent_drafts: "查看智能体草稿",
  list_skills: "查看技能范围",
  import_skill: "导入技能",
  edit_skill_file: "修改技能文件",
  save_skill_draft: "保存技能草稿",
  save_agent_draft: "保存智能体草稿",
};

/** Display labels only; callers retain the original tool identity. */
export function toolLabel(name: string): string {
  return Object.hasOwn(labels, name) ? labels[name] : name;
}
