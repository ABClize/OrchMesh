function object(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function remoteSettings(raw: string) {
  // Only stage data in the editor. Don't echo parser errors containing secrets.
  const invalid = new Error(
    "请粘贴单个远程连接的 JSON，仅支持名称、HTTP(S) 地址、传输方式、令牌和字符串请求头。",
  );
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    throw invalid;
  }
  if (!object(value)) throw invalid;
  let name = "";
  if ("mcpServers" in value) {
    if (
      Object.keys(value).length !== 1 ||
      !object(value.mcpServers) ||
      Object.keys(value.mcpServers).length !== 1
    )
      throw invalid;
    [name, value] = Object.entries(value.mcpServers)[0];
    if (!object(value) || "name" in value) throw invalid;
  }
  if (
    Object.keys(value).some(
      (k) =>
        !["url", "name", "type", "transport", "token", "headers"].includes(k),
    ) ||
    ("transport" in value && "type" in value)
  )
    throw invalid;
  const { url, headers } = value;
  const token = "token" in value ? value.token : "";
  const kind =
    "type" in value
      ? value.type
      : "transport" in value
        ? value.transport
        : "streamable-http";
  const transport = kind === "http" ? "streamable-http" : kind;
  if (transport !== "streamable-http" && transport !== "sse") throw invalid;
  if ("name" in value) {
    if (typeof value.name !== "string") throw invalid;
    name = value.name;
  }
  if (typeof token !== "string" || typeof url !== "string") throw invalid;
  let target: URL;
  try {
    target = new URL(url);
  } catch {
    throw invalid;
  }
  if (
    !["https:", "http:"].includes(target.protocol) ||
    target.username ||
    target.password
  )
    throw invalid;
  if (
    headers !== undefined &&
    (!object(headers) ||
      Object.values(headers).some((v) => typeof v !== "string"))
  )
    throw invalid;
  return {
    name,
    url,
    transport,
    headers: headers ? JSON.stringify(headers, null, 2) : "",
    token,
  } as const;
}
