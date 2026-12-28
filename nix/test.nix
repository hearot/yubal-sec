# Starts yubal in virtual machines, as the NixOS module sets it up.
{
  self,
  testers,
}:

let
  password = "correct horse battery staple";
  apiKey = "0123456789abcdef0123456789abcdef-test";
in
testers.runNixOSTest {
  name = "yubal";

  nodes.machine = {
    imports = [ self.nixosModules.default ];

    # Stand-ins for files of a secrets manager: never do this for real,
    # the Nix store is readable by everyone.
    environment.etc."yubal-password" = {
      text = password;
      mode = "0400";
    };
    environment.etc."yubal-api-keys" = {
      text = ''
        # the test
        ${apiKey}
      '';
      mode = "0400";
    };

    services.yubal = {
      enable = true;
      auth.passwordFile = "/etc/yubal-password";
      auth.apiKeyFile = "/etc/yubal-api-keys";
      settings = {
        YUBAL_TZ = "Europe/Rome";
        YUBAL_SCHEDULER_ENABLED = false;
      };
    };
  };

  # As before this fork had a login: for clients that cannot send an API key
  nodes.noauth = {
    imports = [ self.nixosModules.default ];

    services.yubal = {
      enable = true;
      auth.enable = false;
      settings.YUBAL_SCHEDULER_ENABLED = false;
    };
  };

  testScript = ''
    url = "http://127.0.0.1:8000"
    key = "-H 'X-API-Key: ${apiKey}'"

    def status(machine, arguments):
        return machine.succeed(f"curl -s -o /dev/null -w '%{{http_code}}' {arguments}").strip()

    start_all()
    machine.wait_for_unit("yubal.service")
    machine.wait_for_open_port(8000)

    machine.succeed(f"curl --fail {url}/api/health | grep healthy")
    # The web interface is served, too
    machine.succeed(f"curl --fail {url}/ | grep -i '<title>'")

    with subtest("nothing without a login or an API key"):
        for path in ["/api/jobs", "/api/logs", "/api/scheduler", "/api/cookies/status", "/docs", "/openapi.json"]:
            assert status(machine, f"{url}{path}") == "401", path
        assert status(machine, f"-H 'X-API-Key: wrong' {url}/api/jobs") == "401"
        machine.succeed(f"curl --fail {url}/api/auth/status | grep '\"password_configured\":true'")

    with subtest("the API key of the configuration"):
        machine.succeed(f"curl --fail {key} {url}/api/scheduler | grep Europe/Rome")
        machine.succeed(f"curl --fail -H 'Authorization: Bearer ${apiKey}' {url}/api/jobs")

    with subtest("the password"):
        assert status(machine, f"-H 'Content-Type: application/json' -d '{{\"password\": \"wrong\"}}' {url}/api/auth/login") == "401"
        machine.succeed(
            f"curl --fail -c /tmp/jar -H 'Content-Type: application/json' "
            f"-d '{{\"password\": \"${password}\"}}' {url}/api/auth/login"
        )
        machine.succeed(f"curl --fail -b /tmp/jar {url}/api/jobs")
        machine.succeed(f"curl --fail -b /tmp/jar {url}/api/auth/keys")
        # The secrets are not in the environment of the service
        machine.fail("systemctl show -p Environment yubal.service | grep -e '${apiKey}' -e 'battery'")

    with subtest("API keys from the command line"):
        created = machine.succeed("yubal-api keys create 'telegram bot' | tail -n 1").strip()
        assert created.startswith("yubal_"), created
        machine.succeed(f"curl --fail -H 'X-API-Key: {created}' {url}/api/jobs")
        machine.succeed("yubal-api keys list | grep 'telegram bot'")
        # The .env of the folder it is run from is not for this service
        machine.succeed("mkdir /tmp/elsewhere && echo YUBAL_PORT=none > /tmp/elsewhere/.env")
        machine.succeed("cd /tmp/elsewhere && yubal-api keys list")
        # Run as root, it left nothing the service cannot write to
        machine.succeed("test -z \"$(find /var/lib/yubal ! -user yubal)\"")
        machine.succeed(f"yubal-api keys revoke {created[:10]}")
        assert status(machine, f"-H 'X-API-Key: {created}' {url}/api/jobs") == "401"
        machine.fail("yubal-api")

    with subtest("the command never opens as root what the service points it to"):
        # As a compromised server could do: its own database becomes a link.
        machine.succeed("systemctl stop yubal")
        machine.succeed("cp -a /var/lib/yubal/config/yubal/yubal.db /root/victim.db; chown root:root /root/victim.db; chmod 600 /root/victim.db")
        machine.succeed("mv /var/lib/yubal/config/yubal/yubal.db /var/lib/yubal/config/yubal/kept")
        machine.succeed("ln -s /root/victim.db /var/lib/yubal/config/yubal/yubal.db")
        before = machine.succeed("sha256sum /root/victim.db")
        refused = machine.fail("yubal-api keys create intruder 2>&1")
        # Refused by the file, to the user of the service: root would have
        # been stopped by yubal itself, had the command still been root there.
        assert "unable to open database file" in refused, refused
        assert "not opening it as root" not in refused, refused
        assert machine.succeed("sha256sum /root/victim.db") == before
        machine.succeed("mv /var/lib/yubal/config/yubal/kept /var/lib/yubal/config/yubal/yubal.db")
        machine.succeed("systemctl start yubal")
        machine.wait_for_open_port(8000)

    with subtest("other websites are kept out"):
        assert status(machine, f"{key} -H 'Origin: https://evil.example' {url}/api/jobs") == "403"
        assert status(machine, f"{key} -H 'Origin: moz-extension://0f8fad5b-d9cb-469f-a165-70867728950e' {url}/api/jobs") == "200"

    # The programs it needs are found
    machine.succeed("systemctl show -p MainPID --value yubal.service > /tmp/pid")
    for program in ["ffmpeg", "rsgain", "deno"]:
        machine.succeed(
            f"PATH=$(tr '\\0' '\\n' < /proc/$(cat /tmp/pid)/environ | sed -n 's/^PATH=//p') command -v {program}"
        )

    # Cookies are stored for yubal alone
    machine.succeed(
        f"curl --fail {key} -H 'Content-Type: application/json' "
        "-d '{\"content\": \".youtube.com\\tTRUE\\t/\\tTRUE\\t0\\tSID\\tvalue\"}' "
        f"{url}/api/cookies"
    )
    machine.succeed("test $(stat -c %a /var/lib/yubal/config/ytdlp/cookies.txt) = 600")
    machine.succeed("test $(stat -c %a /var/lib/yubal/config) = 700")
    machine.succeed("test $(stat -c %U /var/lib/yubal/data) = yubal")

    with subtest("without authentication, as before"):
        noauth.wait_for_unit("yubal.service")
        noauth.wait_for_open_port(8000)
        noauth.succeed(f"curl --fail {url}/api/jobs")
        noauth.succeed(f"curl --fail {url}/api/auth/status | grep '\"auth_enabled\":false'")
        # The extension published by the original author sends no key
        noauth.succeed(f"curl --fail -H 'Origin: chrome-extension://abcdefghijklmnopabcdefghijklmnop' {url}/api/jobs")
        assert status(noauth, f"-H 'Origin: https://evil.example' {url}/api/jobs") == "403"
  '';
}
