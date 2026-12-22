{
  lib,
  stdenvNoCC,
  fetchurl,
  python3Packages,
  bun,
  deno,
  ffmpeg-headless,
  nodejs,
  rsgain,
  writableTmpDirAsHomeHook,

  # The commit the package is built from, shown in the web interface
  rev ? "dev",
}:

let
  inherit (lib.importTOML ../pyproject.toml) project;
  inherit (project) version;

  # The programs yubal runs: ffmpeg to convert the tracks, rsgain to tag them
  # with ReplayGain, and Deno for the JavaScript challenges of YouTube.
  runtimePath = lib.makeBinPath [
    deno
    ffmpeg-headless
    rsgain
  ];

  # Only the Python packages, so that changes to anything else rebuild nothing.
  pythonSrc = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../pyproject.toml
      (lib.fileset.fileFilter (file: !file.hasExt "pyc") ../packages)
    ];
  };

  # The version of nixpkgs is not the one uv_build is pinned to, which matters
  # to uv alone.
  relaxBuildSystem = ''
    sed -i -E 's/"uv_build[^"]*"/"uv_build"/' pyproject.toml
  '';

  # YouTube changes all the time, and yt-dlp follows: yubal pins the release it
  # was tested with. Use that very one, as the Docker image does, rather than
  # the one of nixpkgs, which may be older. Its wheel and hash come from
  # uv.lock, so that there is nothing to update here when yt-dlp is.
  lockedYtDlp = lib.findFirst (
    package: package.name == "yt-dlp"
  ) (throw "yubal: yt-dlp is not in uv.lock") (lib.importTOML ../uv.lock).package;

  lockedYtDlpWheel = lib.head lockedYtDlp.wheels;

  yt-dlp = python3Packages.buildPythonPackage {
    pname = "yt-dlp";
    inherit (lockedYtDlp) version;
    format = "wheel";

    src = fetchurl {
      inherit (lockedYtDlpWheel) url;
      sha256 = lib.removePrefix "sha256:" lockedYtDlpWheel.hash;
    };

    # What nixpkgs gives its own yt-dlp, but for the JavaScript of the
    # challenges of YouTube: each release of yt-dlp wants its own version of
    # it, which yubal lets yt-dlp download, as in the Docker image.
    dependencies = lib.filter (
      package: package.pname != "yt-dlp-ejs"
    ) python3Packages.yt-dlp.optional-dependencies.default;

    pythonImportsCheck = [ "yt_dlp" ];

    meta = {
      inherit (python3Packages.yt-dlp.meta) description homepage license;
    };
  };

  yubal = python3Packages.buildPythonPackage {
    pname = "yubal";
    inherit version;
    pyproject = true;

    src = pythonSrc;
    sourceRoot = "${pythonSrc.name}/packages/yubal";

    postPatch = relaxBuildSystem;

    build-system = [ python3Packages.uv-build ];

    dependencies = [
      python3Packages.httpx
      python3Packages.mediafile
      python3Packages.numpy
      python3Packages.pathvalidate
      python3Packages.pydantic
      python3Packages.pyyaml
      python3Packages.rapidfuzz
      python3Packages.unidecode
      python3Packages.ytmusicapi
      yt-dlp
    ]
    # The command line tool
    ++ [
      python3Packages.rich
      python3Packages.typer
    ];

    pythonRelaxDeps = [
      # numpy is pinned to 1.x for the wheels of PyPI to run on old CPUs: the
      # one of nixpkgs is built from source.
      "numpy"
      "yt-dlp"
    ];

    # The Deno of PyPI is a prebuilt binary: use the one of nixpkgs.
    pythonRemoveDeps = [ "deno" ];

    makeWrapperArgs = [
      "--prefix"
      "PATH"
      ":"
      runtimePath
    ];

    nativeCheckInputs = [
      # Exercise the Opus and M4A tag round trips with real media.
      ffmpeg-headless
      python3Packages.pytest-asyncio
      python3Packages.pytest-socket
      python3Packages.pytestCheckHook
    ];

    pythonImportsCheck = [ "yubal" ];

    meta = {
      description = "Command line YouTube Music downloader and library manager";
      homepage = "https://github.com/hearot/yubal-sec";
      license = lib.licenses.mit;
      mainProgram = "yubal";
    };
  };

  web = stdenvNoCC.mkDerivation (finalAttrs: {
    pname = "yubal-web";
    inherit version;

    src = lib.fileset.toSource {
      root = ../web;
      fileset = lib.fileset.difference ../web (
        lib.fileset.unions [
          (lib.fileset.maybeMissing ../web/dist)
          (lib.fileset.maybeMissing ../web/node_modules)
        ]
      );
    };

    # The packages of npm, as listed in bun.lock. Its hash changes with
    # bun.lock: to get the new one, set it to lib.fakeHash and build.
    node_modules = stdenvNoCC.mkDerivation {
      pname = "yubal-web-node_modules";
      inherit version;

      src = lib.fileset.toSource {
        root = ../web;
        fileset = lib.fileset.unions [
          ../web/bun.lock
          ../web/package.json
        ];
      };

      nativeBuildInputs = [
        bun
        writableTmpDirAsHomeHook
      ];

      dontConfigure = true;

      # It would put paths of the Nix store in the output, changing its hash.
      dontFixup = true;

      buildPhase = ''
        runHook preBuild

        export BUN_INSTALL_CACHE_DIR=$(mktemp -d)
        # The packages with prebuilt programs are installed for every CPU, so
        # that the hash below is the same on all of them.
        bun install --frozen-lockfile --ignore-scripts --no-progress \
          --os=linux --cpu="*"

        runHook postBuild
      '';

      installPhase = ''
        runHook preInstall

        mkdir -p $out
        cp -R node_modules $out

        runHook postInstall
      '';

      impureEnvVars = lib.fetchers.proxyImpureEnvVars;

      outputHash = "sha256-eNjhGXJAoNBvz2KgioRBExHql5ZPdLeseiZx+/I7UPQ=";
      outputHashAlgo = "sha256";
      outputHashMode = "recursive";
    };

    nativeBuildInputs = [
      bun
      nodejs
    ];

    env = {
      # Use the same fork revision as a source build without Git.
      VITE_VERSION = (lib.importJSON ../web/package.json).yubalSecTag;
      VITE_COMMIT_SHA = rev;
      VITE_IS_RELEASE = "false";
    };

    buildPhase = ''
      runHook preBuild

      cp -R ${finalAttrs.node_modules}/node_modules .
      chmod -R u+w node_modules
      patchShebangs node_modules

      bun run build

      runHook postBuild
    '';

    installPhase = ''
      runHook preInstall

      cp -R dist $out

      runHook postInstall
    '';
  });
in
python3Packages.buildPythonApplication {
  pname = "yubal-api";
  inherit version;
  pyproject = true;

  src = pythonSrc;
  sourceRoot = "${pythonSrc.name}/packages/api";

  postPatch = relaxBuildSystem;

  build-system = [ python3Packages.uv-build ];

  dependencies = [
    python3Packages.alembic
    python3Packages.croniter
    python3Packages.fastapi
    python3Packages.httpx
    python3Packages.pydantic-settings
    python3Packages.rich
    python3Packages.sqlmodel
    python3Packages.tzdata
    python3Packages.uvicorn
    yubal
  ]
  ++ python3Packages.uvicorn.optional-dependencies.standard;

  # yubal serves the web interface from $YUBAL_ROOT/web/dist
  postInstall = ''
    mkdir -p $out/share/yubal/web
    ln -s ${web} $out/share/yubal/web/dist
  '';

  # The Nix store is read-only: unless told otherwise, keep the music and the
  # settings in the home of the user rather than next to the program.
  preFixup = ''
    makeWrapperArgs+=(
      --prefix PATH : ${runtimePath}
      --set-default YUBAL_ROOT $out/share/yubal
      --run 'export YUBAL_DATA="''${YUBAL_DATA:-''${XDG_DATA_HOME:-$HOME/.local/share}/yubal}"'
      --run 'export YUBAL_CONFIG="''${YUBAL_CONFIG:-''${XDG_CONFIG_HOME:-$HOME/.config}/yubal}"'
    )
  '';

  nativeCheckInputs = [
    python3Packages.pytest-asyncio
    python3Packages.pytest-socket
    python3Packages.pytestCheckHook
  ];

  # The settings are read when the modules are imported
  preCheck = ''
    export YUBAL_ROOT=$(mktemp -d)
  '';

  pythonImportsCheck = [ "yubal_api" ];

  passthru = {
    inherit web yt-dlp;
    cli = yubal;
  };

  meta = {
    description = "Self-hosted YouTube Music downloader";
    homepage = "https://github.com/hearot/yubal-sec";
    license = lib.licenses.mit;
    mainProgram = "yubal-api";
    platforms = lib.platforms.linux;
  };
}
