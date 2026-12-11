import { GLOBE_X_ICON, SETTINGS_ICON } from "@/lib/icons";
import { rawHtml } from "@/lib/raw-html";
import van from "vanjs-core";
import { Header } from "./header";

const { div, h1, p, button } = van.tags;

type Reason = "unreachable" | "key_required" | "key_invalid";

interface ConnectionErrorPageProps {
  reason?: Reason;
  onSettings: () => void;
}

const MESSAGES: Record<Reason, { title: string; text: string }> = {
  unreachable: {
    title: "Connection Failed",
    text: "Your server couldn't be reached. Check that it's running or update the URL in settings.",
  },
  key_required: {
    title: "API Key Needed",
    text: "Your server asks for a login. Create an API key in its web interface and paste it in settings.",
  },
  key_invalid: {
    title: "API Key Refused",
    text: "Your server doesn't accept the API key. It may have been revoked: create a new one and update it in settings.",
  },
};

export function ConnectionErrorPage({
  reason = "unreachable",
  onSettings,
}: ConnectionErrorPageProps) {
  const { title, text } = MESSAGES[reason];
  return div(
    Header({ onSettings }),
    div(
      { class: "p-4 flex flex-col gap-4" },
      div(
        { class: "flex flex-col items-center gap-1 px-4 py-2" },
        div(
          { class: "mb-2 text-mist-500 [&>svg]:size-10" },
          rawHtml(GLOBE_X_ICON),
        ),
        h1({ class: "text-base font-semibold" }, title),
        p({ class: "text-center text-sm text-mist-400" }, text),
      ),
      button(
        {
          class:
            "w-full flex items-center justify-center gap-2 rounded-lg border border-mist-700 bg-mist-800/50 px-4 py-2.5 text-sm font-semibold text-mist-200 transition-colors hover:border-mist-600 hover:bg-mist-800 [&>svg]:size-[18px] [&>svg]:shrink-0 [&>svg]:text-mist-400",
          onclick: onSettings,
        },
        rawHtml(SETTINGS_ICON),
        "Open Settings",
      ),
    ),
  );
}
