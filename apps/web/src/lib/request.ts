function pause(milliseconds: number, signal?: AbortSignal | null) {
  signal?.throwIfAborted();
  return new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, milliseconds);
    function abort() {
      clearTimeout(timer);
      reject(signal?.reason);
    }
    signal?.addEventListener("abort", abort, { once: true });
  });
}

/** Retry only reads: a rejected mutation may already have reached the server. */
export async function fetchRequest(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const request = input instanceof Request ? input : undefined;
  const method = (init?.method ?? request?.method ?? "GET").toUpperCase();
  const read = method === "GET" || method === "HEAD";
  const signal = init?.signal ?? request?.signal;
  for (let attempt = 0; ; attempt++) {
    signal?.throwIfAborted();
    try {
      return await fetch(input, init);
    } catch (error) {
      if (!read || !(error instanceof TypeError) || signal?.aborted)
        throw error;
      if (attempt === 2)
        throw new Error("与服务的连接中断，请稍后重试。", { cause: error });
      await pause(250 * 2 ** attempt, signal);
    }
  }
}
