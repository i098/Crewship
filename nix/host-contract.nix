# What every home generation built from nix/home/crew.nix gives a host. Fleet repositories read this as
# crewship.lib.hostContract instead of naming Crewship's module internals, so a rename here fails Crewship's own
# host-contract check first.
{ lib }:
rec {
  # Home files, relative to the home directory, that every host gets.
  homeFiles = [
    ".config/systemd/user/rex.socket"
    ".config/systemd/user/rex.service"
    ".config/systemd/user/sockets.target.wants/rex.socket"
  ];
  # The home.activation step that starts the wanted user units, rex.socket among them, when services are on.
  activationStep = "manageUserUnits";
  # Each way a home-manager config breaks the contract; an empty list means it meets it.
  problems = config:
    map (f: "missing home file ${f}") (lib.filter (f: !(config.home.file ? ${f})) homeFiles)
    ++ (if !(config.home.activation ? ${activationStep}) then [ "missing activation step ${activationStep}" ]
      else if !(lib.hasInfix "crewship-manage-user-units" config.home.activation.${activationStep}.data)
      then [ "activation step ${activationStep} does not run crewship-manage-user-units" ]
      else [ ]);
}
