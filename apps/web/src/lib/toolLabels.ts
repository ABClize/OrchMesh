const labels: Readonly<Record<string, string>> = {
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
  present: "展示文件",
  request_execution: "准备运行环境",
  collaboration_status: "查看协作进度",
  list_agent_tasks: "查看任务进度",
  start_agent_task: "分派任务",
  wait_for_tasks: "等待任务完成",
  wait_agent_tasks: "等待任务完成",
  get_task_result: "读取任务结果",
  discover_agents: "查找智能体",
  search_knowledge: "搜索知识库",
  remember_preference: "保存个人偏好",
  inspect_skill: "查看技能",
  list_agent_drafts: "查看智能体草稿",
  list_skills: "查找技能",
  import_skill: "导入技能",
  edit_skill_file: "修改技能文件",
  save_skill_draft: "保存技能草稿",
  save_agent_draft: "保存智能体草稿",
};

/** Display labels only; callers retain the original tool identity. */
export function toolLabel(name: string): string {
  return Object.hasOwn(labels, name) ? labels[name] : name;
}
