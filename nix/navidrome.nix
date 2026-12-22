{ config, lib, ... }:

let
  yubal = config.services.yubal;
  cfg = yubal.navidrome;
  credentials = "/run/credentials/yubal-navidrome.service";
  importKey = lib.optional (cfg.yubalKeyFile != null) "import-key:${cfg.yubalKeyFile}";
in
{
  options.services.yubal.navidrome = {
    enable = lib.mkEnableOption "the separate Navidrome library scan worker";

    url = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:4533";
      description = "Navidrome base URL, including any base path.";
    };

    yubalUrl = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:${toString yubal.port}";
      defaultText = lib.literalMD "the local Yubal server on its configured port";
      description = "Yubal base URL, including any base path.";
    };

    apiKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.externalPath;
      default = null;
      example = "/run/secrets/navidrome-player-key";
      description = "File outside the Nix store with a Navidrome admin player API key.";
    };

    yubalKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.externalPath;
      default = null;
      example = "/run/secrets/yubal-import-key";
      description = ''
        File outside the Nix store with a dedicated Yubal import key of at
        least 32 characters. The two services receive separate copies.
      '';
    };

    libraryId = lib.mkOption {
      type = lib.types.nullOr lib.types.ints.positive;
      default = null;
      description = "Library ID, required when Navidrome lists multiple libraries.";
    };

    musicRoot = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/music";
      description = ''
        Absolute library root as reported by Navidrome. Enables playlist
        verification when Report Real Path is on for this player.
      '';
    };

    publicUrl = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "https://music.example.org";
      description = "Optional browser-facing Navidrome URL for verified playlist links.";
    };

    settleSeconds = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 30;
      description = "Seconds to wait for further changes after the queue drains.";
    };

    scanTimeoutSeconds = lib.mkOption {
      type = lib.types.ints.positive;
      default = 600;
      description = "Seconds to wait for a scan to finish before retrying.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = yubal.enable;
        message = "services.yubal.navidrome requires services.yubal.enable.";
      }
      {
        assertion = yubal.auth.enable;
        message = "services.yubal.navidrome requires authentication for the scoped import key.";
      }
      {
        assertion =
          cfg.apiKeyFile != null && cfg.yubalKeyFile != null && cfg.apiKeyFile != cfg.yubalKeyFile;
        message = "Set distinct services.yubal.navidrome.apiKeyFile and yubalKeyFile.";
      }
    ];

    systemd.services.yubal = {
      environment = {
        YUBAL_LIBRARY_IMPORT_ENABLED = "true";
        YUBAL_IMPORT_KEY_FILE = "/run/credentials/yubal.service/import-key";
      };
      serviceConfig.LoadCredential = importKey;
    };

    systemd.services.yubal-navidrome = {
      description = "Request Navidrome scans for pending Yubal changes";
      wantedBy = [ "multi-user.target" ];
      wants = [ "yubal.service" ];
      after = [ "yubal.service" ];

      environment = {
        YUBAL_URL = cfg.yubalUrl;
        YUBAL_IMPORT_KEY_FILE = "${credentials}/import-key";
        NAVIDROME_URL = cfg.url;
        NAVIDROME_API_KEY_FILE = "${credentials}/player-key";
        NAVIDROME_SETTLE_SECONDS = toString cfg.settleSeconds;
        NAVIDROME_SCAN_TIMEOUT_SECONDS = toString cfg.scanTimeoutSeconds;
      }
      // lib.optionalAttrs (cfg.libraryId != null) {
        NAVIDROME_LIBRARY_ID = toString cfg.libraryId;
      }
      // lib.optionalAttrs (cfg.musicRoot != null) {
        NAVIDROME_MUSIC_ROOT = cfg.musicRoot;
      }
      // lib.optionalAttrs (cfg.publicUrl != null) {
        NAVIDROME_PUBLIC_URL = cfg.publicUrl;
      };

      serviceConfig = {
        ExecStart = "${yubal.package}/bin/yubal-navidrome";
        LoadCredential = importKey ++ lib.optional (cfg.apiKeyFile != null) "player-key:${cfg.apiKeyFile}";
        Restart = "on-failure";
        RestartSec = 10;

        DynamicUser = true;
        UMask = "0077";
        InaccessiblePaths = [
          "-/var/lib/yubal"
          "-/var/cache/yubal"
        ] ++ lib.optional (yubal.dataDir != "/var/lib/yubal/data") "-${yubal.dataDir}";
        CapabilityBoundingSet = "";
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateTmp = true;
        ProcSubset = "pid";
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        ProtectSystem = "strict";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [
          "@system-service"
          "~@privileged"
        ];
        SystemCallErrorNumber = "EPERM";
      };
    };
  };
}
