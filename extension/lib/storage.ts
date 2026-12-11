import { storage } from "wxt/utils/storage";

export const yubalUrl = storage.defineItem<string>("sync:yubalUrl");
export const yubalUrlDraft = storage.defineItem<string>(
  "session:yubalUrlDraft",
);
// A secret: kept on this device, and not sent to the browser's sync service
// with the rest of the settings.
export const yubalApiKey = storage.defineItem<string>("local:yubalApiKey");
