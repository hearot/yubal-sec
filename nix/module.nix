self:
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.services.yubal;

  stateDir = "/var/lib/yubal";
  cacheDir = "/var/cache/yubal";
  # Where systemd puts the files of LoadCredential, for yubal alone
  credentialsDir = "/run/credentials/yubal.service";

  # "yubal-api keys create NAME" and the like, against the database of the
  # service. Run as root, it becomes the user of the service before it opens
  # anything: that user owns the folder of the database, and could put there a
  # link to a file of root.
  manage = pkgs.writeShellScriptBin "yubal-api" ''
    export YUBAL_DATA=${lib.escapeShellArg cfg.dataDir}
    export YUBAL_CONFIG=${stateDir}/config
    if [ "$#" -eq 0 ] || [ "$1" = serve ]; then
      echo "The server is run by systemd: systemctl status yubal" >&2
      echo "Usage: yubal-api keys {create NAME|list|revoke ID} | logout-all" >&2
      exit 64
    fi
    # Not in the folder of the caller, which that user may be unable to enter,
    # and whose .env would be read.
    cd /
    if [ "$(${pkgs.coreutils}/bin/id -u)" -eq 0 ]; then
      exec ${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg cfg.user} \
        -g ${lib.escapeShellArg cfg.group} -- ${lib.getExe cfg.package} "$@"
    fi
    exec ${lib.getExe cfg.package} "$@"
  '';
in
{
  imports = [ ./navidrome.nix ];

  options.services.yubal = {
    enable = lib.mkEnableOption "yubal, a self-hosted YouTube Music downloader";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalMD "the `default` package of this flake";
      description = "The yubal package to use.";
    };

    host = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      example = "0.0.0.0";
      description = ''
        Address yubal listens on. On other addresses than the default, keep
        {option}`services.yubal.auth.enable` on: without it, whoever can
        reach yubal can use it.
      '';
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8000;
      description = "Port yubal listens on.";
    };

    openFirewall = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Whether to open the port of yubal in the firewall. It has no effect
        unless {option}`services.yubal.host` is changed, too.
      '';
    };

    dataDir = lib.mkOption {
      type = lib.types.path;
      default = "${stateDir}/data";
      example = "/srv/music";
      description = ''
        Directory of the music library, where the tracks are downloaded to. It
        is created if it does not exist, and it may be read by everyone, as its
        files are, so that a media server may be pointed at it.

        The settings of yubal, the cookies of YouTube among them, are kept in
        `${stateDir}/config`, which only yubal may read.
      '';
    };

    user = lib.mkOption {
      type = lib.types.str;
      default = "yubal";
      description = ''
        User yubal runs as, and that owns the music library. It is created
        only if it is the default one.
      '';
    };

    group = lib.mkOption {
      type = lib.types.str;
      default = "yubal";
      description = ''
        Group yubal runs as, and that owns the music library. It is created
        only if it is the default one.
      '';
    };

    auth = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = ''
          Whether yubal asks for the password, or for an API key, before
          doing anything. Turn it off only for clients that cannot send an
          API key, in a network you trust: whoever reaches yubal can then
          queue downloads, read its logs and replace its YouTube cookies.
        '';
      };

      passwordFile = lib.mkOption {
        type = lib.types.nullOr lib.types.externalPath;
        default = null;
        example = "/run/secrets/yubal-password";
        description = ''
          File with the password of the web interface, on its first line. It
          is handed to yubal by systemd, so that it may be readable by root
          only, and must not be in the Nix store.

          API keys for the browser extension and other programs are created
          in the web interface, once logged in, or with
          `yubal-api keys create NAME` as root.
        '';
      };

      apiKeyFile = lib.mkOption {
        type = lib.types.nullOr lib.types.externalPath;
        default = null;
        example = "/run/secrets/yubal-api-keys";
        description = ''
          File with API keys set by you instead of created by yubal, one per
          line, each of 32 characters at least (`openssl rand -base64 32`).
          Read like {option}`services.yubal.auth.passwordFile`.
        '';
      };

      botKeyFile = lib.mkOption {
        type = lib.types.nullOr lib.types.externalPath;
        default = null;
        example = "/run/secrets/yubal-bot-key";
        description = ''
          File with one dedicated bot API key of at least 32 characters.
          Read like {option}`services.yubal.auth.passwordFile`.
        '';
      };
    };

    settings = lib.mkOption {
      type = lib.types.attrsOf (
        lib.types.oneOf [
          lib.types.str
          lib.types.int
          lib.types.bool
        ]
      );
      default = { };
      example = lib.literalExpression ''
        {
          YUBAL_TZ = "Europe/Rome";
          YUBAL_SCHEDULER_CRON = "0 4 * * *";
          YUBAL_AUDIO_FORMAT = "m4a";
          YUBAL_WORD_SYNCED_LYRICS = true;
          YUBAL_PLAYLISTS_DIR = "Playlists";
        }
      '';
      description = ''
        Settings of yubal, as the environment variables listed in its README.
        They end up in the Nix store, which is readable by everyone: secrets
        belong in {option}`services.yubal.environmentFile`.
      '';
    };

    environmentFile = lib.mkOption {
      type = lib.types.nullOr lib.types.externalPath;
      default = null;
      example = "/run/secrets/yubal.env";
      description = ''
        File with further settings, one `NAME=value` per line. It is read by
        systemd, so that it may be readable by root only, and must not be in
        the Nix store.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = !(cfg.settings ? YUBAL_ROOT);
        message = "services.yubal.settings: YUBAL_ROOT is set by the package, do not change it.";
      }
      {
        assertion = !(cfg.settings ? YUBAL_AUTH_PASSWORD || cfg.settings ? YUBAL_API_KEY);
        message = ''
          services.yubal.settings ends up in the Nix store, which everyone can read: set
          services.yubal.auth.passwordFile and services.yubal.auth.apiKeyFile instead.
        '';
      }
      {
        assertion =
          !(
            cfg.settings ? YUBAL_AUTH
            || cfg.settings ? YUBAL_AUTH_PASSWORD_FILE
            || cfg.settings ? YUBAL_API_KEY_FILE
            || cfg.settings ? YUBAL_BOT_KEY_FILE
          );
        message = "services.yubal.settings: use the services.yubal.auth options for authentication.";
      }
      {
        assertion =
          !cfg.auth.enable
          || cfg.auth.passwordFile != null
          || cfg.auth.apiKeyFile != null
          || cfg.environmentFile != null;
        message = ''
          yubal lets nobody in without a password or an API key: set
          services.yubal.auth.passwordFile (or apiKeyFile). To run it without a login,
          in a network you trust, set services.yubal.auth.enable = false.
        '';
      }
    ];

    environment.systemPackages = [ manage ];

    users.users = lib.mkIf (cfg.user == "yubal") {
      yubal = {
        isSystemUser = true;
        inherit (cfg) group;
        home = stateDir;
      };
    };

    users.groups = lib.mkIf (cfg.group == "yubal") { yubal = { }; };

    networking.firewall.allowedTCPPorts = lib.mkIf cfg.openFirewall [ cfg.port ];

    systemd.tmpfiles.settings.yubal = lib.mkIf (cfg.dataDir != "${stateDir}/data") {
      ${cfg.dataDir}.d = {
        inherit (cfg) user group;
        mode = "0755";
      };
    };

    systemd.services.yubal = {
      description = "Self-hosted YouTube Music downloader";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];

      environment = {
        YUBAL_HOST = cfg.host;
        YUBAL_PORT = toString cfg.port;
        YUBAL_DATA = cfg.dataDir;
        YUBAL_CONFIG = "${stateDir}/config";
        YUBAL_TEMP = "${cacheDir}/tmp";
        YUBAL_AUTH = lib.boolToString cfg.auth.enable;

        # yt-dlp and Deno keep their caches there
        HOME = stateDir;
        XDG_CACHE_HOME = cacheDir;
      }
      // lib.optionalAttrs (cfg.auth.passwordFile != null) {
        YUBAL_AUTH_PASSWORD_FILE = "${credentialsDir}/password";
      }
      // lib.optionalAttrs (cfg.auth.apiKeyFile != null) {
        YUBAL_API_KEY_FILE = "${credentialsDir}/api-keys";
      }
      // lib.optionalAttrs (cfg.auth.botKeyFile != null) {
        YUBAL_BOT_KEY_FILE = "${credentialsDir}/bot-key";
      }
      // lib.mapAttrs (
        _: value: if lib.isBool value then lib.boolToString value else toString value
      ) cfg.settings;

      serviceConfig = {
        ExecStart = lib.getExe cfg.package;
        EnvironmentFile = lib.mkIf (cfg.environmentFile != null) cfg.environmentFile;
        LoadCredential =
          lib.optional (cfg.auth.passwordFile != null) "password:${cfg.auth.passwordFile}"
          ++ lib.optional (cfg.auth.apiKeyFile != null) "api-keys:${cfg.auth.apiKeyFile}"
          ++ lib.optional (cfg.auth.botKeyFile != null) "bot-key:${cfg.auth.botKeyFile}";
        Restart = "on-failure";
        RestartSec = 10;

        User = cfg.user;
        Group = cfg.group;

        # /var/lib/yubal may be traversed to reach the library inside it, while
        # the settings and the caches are for yubal alone. systemd gives every
        # directory of StateDirectory the same mode, at each start: the one of
        # the settings is therefore made here.
        StateDirectory = [ "yubal" ] ++ lib.optional (cfg.dataDir == "${stateDir}/data") "yubal/data";
        StateDirectoryMode = "0755";
        ExecStartPre = [
          "${pkgs.coreutils}/bin/mkdir -p ${stateDir}/config"
          "${pkgs.coreutils}/bin/chmod 0700 ${stateDir}/config"
        ];
        CacheDirectory = "yubal";
        CacheDirectoryMode = "0700";
        ReadWritePaths = lib.optional (cfg.dataDir != "${stateDir}/data") cfg.dataDir;
        # The tracks may be read by everyone. The cookies are written with
        # mode 0600 by yubal itself.
        UMask = "0022";

        # No MemoryDenyWriteExecute: Deno compiles JavaScript at run time.
        CapabilityBoundingSet = "";
        LockPersonality = true;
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
