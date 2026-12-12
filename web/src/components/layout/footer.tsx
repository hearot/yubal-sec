import { GithubIcon, KofiIcon } from "@/components/icons";

// The release, the commit, or the releases when the build knows neither (as
// the ones of Docker Compose, which build without git)
const SOURCE_PATH = __IS_RELEASE__
  ? `releases/tag/${__VERSION__}`
  : __COMMIT_SHA__ === "dev"
    ? "releases"
    : `commit/${__COMMIT_SHA__}`;

export function Footer() {
  return (
    <footer className="mx-auto max-w-5xl px-4 py-6">
      <div className="flex flex-col items-center gap-2 text-center">
        <p className="text-muted font-mono text-xs">
          Made by{" "}
          <a
            href="https://github.com/guillevc"
            target="_blank"
            rel="noopener noreferrer"
            className="group text-accent hover:text-foreground"
          >
            <GithubIcon className="-mt-px inline h-4 w-4" />{" "}
            <span className="group-hover:underline">guillevc</span>
          </a>
          {" · forked by "}
          <a
            href="https://github.com/hearot"
            target="_blank"
            rel="noopener noreferrer"
            className="group text-accent hover:text-foreground"
          >
            <GithubIcon className="-mt-px inline h-4 w-4" />{" "}
            <span className="group-hover:underline">hearot</span>
          </a>
          {" · Support via "}
          <a
            href="https://ko-fi.com/guillevc"
            target="_blank"
            rel="noopener noreferrer"
            className="group text-accent hover:text-[#FF5E5B]"
          >
            <KofiIcon className="-mt-px inline h-4 w-4" />{" "}
            <span className="group-hover:underline">Ko-fi</span>
          </a>
        </p>
        <p className="text-muted/70 font-mono text-xs">
          Powered by{" "}
          <a
            href="https://github.com/yt-dlp/yt-dlp"
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-foreground hover:underline"
          >
            yt-dlp
          </a>
          {" & "}
          <a
            href="https://github.com/sigma67/ytmusicapi"
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-foreground hover:underline"
          >
            ytmusicapi
          </a>
          {" · "}
          <a
            href={`https://github.com/hearot/yubal-sec/${SOURCE_PATH}`}
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-foreground hover:underline"
          >
            {__VERSION__}
          </a>
        </p>
      </div>
    </footer>
  );
}
