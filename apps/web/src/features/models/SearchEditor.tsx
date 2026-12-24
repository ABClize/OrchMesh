import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { platformRequest } from "@/lib/platform";
import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import type { Search } from "./types";

export function SearchEditor({
  search,
  onClose,
  onSaved,
}: {
  search: Search;
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { enabled, api, base_url, model, revision } = search;
  const initial = { enabled, api, base_url, model, revision, api_key: "" };
  const [form, setForm] = useState(initial);
  const keepKey =
    search.has_key && form.api === api && form.base_url === base_url;
  const dirty = JSON.stringify(form) !== JSON.stringify(initial);
  useUnsavedChanges(dirty);
  const save = useMutation({
    mutationFn: async () => {
      await platformRequest(
        "/settings/search",
        "PUT",
        form.enabled ? form : { ...form, base_url: "", model: "", api_key: "" },
      );
      await onSaved();
    },
  });
  const close = () => {
    if (save.isPending) return;
    if (dirty) requestNavigation(onClose);
    else onClose();
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>网页搜索</DialogTitle>
          <DialogDescription>
            搜索使用独立密钥。
            {revision === "environment"
              ? "保存后将优先使用管理后台的配置。"
              : "当前使用管理后台的配置。"}
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <fieldset disabled={save.isPending} className="min-w-0">
            <FieldGroup>
              <Field orientation="horizontal">
                <input
                  type="checkbox"
                  id="search-enabled"
                  checked={form.enabled}
                  onChange={(e) =>
                    setForm({ ...form, enabled: e.target.checked, api_key: "" })
                  }
                />
                <FieldLabel htmlFor="search-enabled">启用网页搜索</FieldLabel>
              </Field>
              {form.enabled ? (
                <>
                  <Field>
                    <FieldLabel htmlFor="search-api">搜索协议</FieldLabel>
                    <NativeSelect
                      id="search-api"
                      value={form.api}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          api: e.target.value as Search["api"],
                          base_url: "",
                          model: "",
                          api_key: "",
                        })
                      }
                    >
                      <NativeSelectOption value="dashscope">
                        阿里云百炼 · DashScope
                      </NativeSelectOption>
                      <NativeSelectOption value="anthropic-messages">
                        Anthropic Messages
                      </NativeSelectOption>
                    </NativeSelect>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="search-url">搜索 API 地址</FieldLabel>
                    <Input
                      required
                      type="url"
                      id="search-url"
                      value={form.base_url}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          base_url: e.target.value,
                          api_key: "",
                        })
                      }
                    />
                    <FieldDescription className="wrap-anywhere">
                      {form.api === "dashscope"
                        ? "填写百炼业务空间地址，例如 https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1"
                        : "填写支持网页搜索工具的服务地址，省略 /messages。"}
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="search-model">搜索模型 ID</FieldLabel>
                    <Input
                      required
                      id="search-model"
                      value={form.model}
                      onChange={(e) =>
                        setForm({ ...form, model: e.target.value })
                      }
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="search-secret">
                      搜索 API 密钥
                    </FieldLabel>
                    <Input
                      required={!keepKey}
                      type="password"
                      autoComplete="new-password"
                      id="search-secret"
                      value={form.api_key}
                      placeholder={
                        keepKey ? "已配置，留空保持不变" : "输入独立搜索密钥"
                      }
                      onChange={(e) =>
                        setForm({ ...form, api_key: e.target.value })
                      }
                    />
                  </Field>
                </>
              ) : (
                <FieldDescription>
                  保存后将清除后台的搜索配置，忽略环境中的搜索设置。仍可读取指定网页。
                </FieldDescription>
              )}
            </FieldGroup>
          </fieldset>
          {save.error && (
            <Alert variant="destructive" className="mt-4">
              <AlertDescription>{save.error.message}</AlertDescription>
            </Alert>
          )}
          <div className="mt-6 flex justify-end gap-2">
            <Button
              type="button"
              variant="ghost"
              disabled={save.isPending}
              onClick={close}
            >
              取消
            </Button>
            <Button type="submit" disabled={save.isPending}>
              保存搜索设置
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
