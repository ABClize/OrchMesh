import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

type ModelInfo = {
  id: string;
  name: string;
  efforts: { id: string; label: string }[];
};

export function useChatModels(modelId?: string | null, enabled = true) {
  const info = useQuery({
    queryKey: ["model"],
    enabled,
    staleTime: 60000,
    refetchOnWindowFocus: true,
    refetchInterval: 30000,
    retry: 2,
    retryDelay: 1500,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/model", { signal });
      if (error || !data) throw new Error("模型能力暂不可用");
      return data as { default_model: string | null; models: ModelInfo[] };
    },
  });
  const selected = info.data?.models.find(
    (m) => m.id === (modelId || info.data.default_model),
  );
  return { info, selected };
}
