{
  description = "Self-hosted YouTube Music downloader";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs =
    { self, nixpkgs }:
    let
      inherit (nixpkgs) lib;

      forAllSystems =
        f:
        lib.genAttrs [
          "x86_64-linux"
          "aarch64-linux"
        ] (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAllSystems (
        pkgs:
        let
          yubal = pkgs.callPackage ./nix/package.nix {
            rev = self.shortRev or self.dirtyShortRev or "dev";
          };
        in
        {
          default = yubal;
          # The command line tool alone (`yubal download ...`), without the server
          cli = yubal.cli;
          # The files of the web interface, as built by Vite
          web = yubal.web;
        }
      );

      # Building the packages runs the tests of the Python code, too.
      checks = forAllSystems (
        pkgs:
        self.packages.${pkgs.stdenv.hostPlatform.system}
        // {
          module = pkgs.callPackage ./nix/test.nix { inherit self; };
        }
      );

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = [
            pkgs.bun
            pkgs.deno
            pkgs.ffmpeg-headless
            pkgs.python312
            pkgs.rsgain
            pkgs.ruff
            pkgs.uv
          ];

          # Let uv use the Python of Nix instead of downloading one, which
          # would not run on NixOS.
          env.UV_PYTHON_DOWNLOADS = "never";

          shellHook = ''
            export YUBAL_ROOT="''${YUBAL_ROOT:-$PWD}"
          '';
        };
      });

      nixosModules.default = import ./nix/module.nix self;

      formatter = forAllSystems (pkgs: pkgs.nixfmt-tree);
    };
}
