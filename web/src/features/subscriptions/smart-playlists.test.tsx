import { expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { SmartPlaylists } from "./smart-playlists";

test("the preset chooser identifies the active playlists for the subscription", () => {
  const html = renderToStaticMarkup(
    <SmartPlaylists selected={["favorites"]} onChange={() => {}} />,
  );
  expect(html).toContain("Never played");
  expect(html).toContain("Favorites");
  expect(html).toContain("Rediscover");
  expect(html.match(/type="checkbox"/g)).toHaveLength(3);
  expect(html.match(/checked=""/g)).toHaveLength(1);
});
