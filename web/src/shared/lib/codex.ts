import { toJson, type JsonObject, type JsonValue } from "@bufbuild/protobuf";
import { ValueSchema } from "@bufbuild/protobuf/wkt";

import { codexClient } from "./clients";

/**
 * Calls a Codex app-server method the server lets through. A thread method
 * takes its thread from `chatId`; the rest are the administrator's.
 */
export async function callCodex<T = JsonValue>(
  method: string,
  params: JsonObject = {},
  chatId?: bigint
): Promise<T> {
  const response = await codexClient.call({ method, params, chatId });
  return (response.result ? toJson(ValueSchema, response.result) : null) as T;
}
