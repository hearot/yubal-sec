import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "wxt";

export default defineConfig({
  zip: {
    name: "yubal-sec-extension",
    artifactTemplate: "{{name}}-{{packageVersion}}-{{browser}}.zip",
    sourcesTemplate: "{{name}}-{{packageVersion}}-sources.zip",
    zipSources: true,
  },
  modules: ["@wxt-dev/auto-icons"],
  autoIcons: {
    baseIconPath: "assets/icon.svg",
    developmentIndicator: false,
  },
  manifest: {
    name: "yubal-sec",
    description: "Send YouTube URLs to your yubal-sec instance",
    homepage_url: "https://github.com/hearot/yubal-sec",
    permissions: ["storage", "activeTab", "tabs"],
    browser_specific_settings: {
      gecko: {
        // Its own: the add-on of the original yubal keeps working next to it
        id: "yubal-sec@hearot.github.io",
        // @ts-expect-error -- not yet in WXT's type definitions
        data_collection_permissions: {
          required: ["none"],
          optional: [],
        },
      },
    },
  },
  vite: () => ({
    plugins: [tailwindcss()],
  }),
});
