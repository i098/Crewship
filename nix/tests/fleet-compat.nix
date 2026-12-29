{ pkgs, system-manager, hostContract }:
let
  lib = pkgs.lib;

  fullFacts = {
    processor_vcpus = 8;
    memtotal_mb = 16384;
    swaptotal_mb = 0;
    distribution_release = "noble";
  };

  evalSystem = doc: facts:
    let
      evaled = lib.evalModules {
        modules = [
          {
            options.assertions = lib.mkOption {
              type = lib.types.listOf (lib.types.attrsOf lib.types.anything);
              default = [ ];
            };
            config._module.args.pkgs = pkgs;
          }
          ../system/host.nix
          {
            crewship = {
              config = doc;
              inherit facts;
            };
          }
        ];
      };
    in
    evaled.config;

  defaultSystem = system-manager.lib.makeSystemConfig {
    modules = [
      ../system/base.nix
      {
        crewship = {
          config = { };
          facts = fullFacts;
        };
      }
    ];
  };

  allToolsHome = import ../home/tools.nix {
    inherit lib pkgs;
    cs = {
      doc = {
        profiles = {
          chat = true;
          jj = true;
          development = true;
          sgrep = true;
          gateway = true;
          agents = true;
        };
        runner_up = { };
        signal = { };
      };
      on = _: true;
    };
  };

  actualLocalBins = lib.sort lib.lessThan (
    map (lib.removePrefix ".local/bin/") (
      lib.filter (lib.hasPrefix ".local/bin/") (builtins.attrNames allToolsHome.home.file)
    )
  );

  walkTrueBools = prefix: attrs:
    builtins.concatLists (map (k:
      let
        v = attrs.${k};
        p = if prefix == "" then k else "${prefix}.${k}";
      in
      if builtins.elem k [ "config" "facts" "vars" "host" ] then [ ]
      else if builtins.isBool v then lib.optional v p
      else if builtins.isAttrs v then walkTrueBools p v
      else [ ]
    ) (builtins.attrNames attrs));

  defaultSystemBools = walkTrueBools "crewship" defaultSystem.config.crewship;
  hostTrueBools = lib.optional (defaultSystem.config.crewship.host.manageProfilePath or false) "crewship.host.manageProfilePath";
  docTrueBools = [ "browser_prune.enabled" "fleet.memory_caps.enabled" ];
  actualDefaultOnOptions = lib.sort lib.lessThan (lib.unique (defaultSystemBools ++ hostTrueBools ++ docTrueBools));

  optionDisableDoc = opt:
    if opt == "fleet.memory_caps.enabled" then { fleet.memory_caps.enabled = false; }
    else throw "fleet-compat has no disable override for ${opt}";

  hasDuplicates = xs: builtins.length (lib.unique xs) != builtins.length xs;

  contractProblems = hc: expectedBins: expectedDefaults:
    let
      missingFields = lib.filter (f: !(hc ? ${f})) [
        "contractVersion"
        "homeFiles"
        "activationStep"
        "problems"
        "requiredFacts"
        "requiredFactsByOption"
        "defaultOnOptions"
        "localBinNames"
      ];
    in
    map (f: "missing hostContract field ${f}") missingFields
    ++ lib.optionals (hc ? contractVersion && hc.contractVersion != 1) [
      "hostContract.contractVersion must be 1"
    ]
    ++ lib.optionals (hc ? homeFiles && !(builtins.isList hc.homeFiles && hc.homeFiles != [ ])) [
      "hostContract.homeFiles must be a non-empty list"
    ]
    ++ lib.optionals (hc ? activationStep && !(builtins.isString hc.activationStep && hc.activationStep != "")) [
      "hostContract.activationStep must be a non-empty string"
    ]
    ++ lib.optionals (hc ? problems && !(builtins.isFunction hc.problems)) [
      "hostContract.problems must be a function"
    ]
    ++ lib.optionals (hc ? requiredFacts && !(builtins.isList hc.requiredFacts)) [
      "hostContract.requiredFacts must be a list"
    ]
    ++ lib.optionals (hc ? requiredFactsByOption && !(builtins.isAttrs hc.requiredFactsByOption)) [
      "hostContract.requiredFactsByOption must be an attrset"
    ]
    ++ lib.optionals (hc ? defaultOnOptions) (
      if !(builtins.isList hc.defaultOnOptions) then [ "hostContract.defaultOnOptions must be a list" ]
      else
        let
          missing = lib.filter (o: !(builtins.elem o hc.defaultOnOptions)) expectedDefaults;
          extra = lib.filter (o: !(builtins.elem o expectedDefaults)) hc.defaultOnOptions;
        in
        lib.optional (hasDuplicates hc.defaultOnOptions) "hostContract.defaultOnOptions contains duplicates"
        ++ map (o: "defaultOnOptions missing ${o}") missing
        ++ map (o: "defaultOnOptions lists non-default option ${o}") extra
    )
    ++ lib.optionals (hc ? localBinNames) (
      if !(builtins.isList hc.localBinNames) then [ "hostContract.localBinNames must be a list" ]
      else
        let
          missing = lib.filter (b: !(builtins.elem b hc.localBinNames)) expectedBins;
          extra = lib.filter (b: !(builtins.elem b expectedBins)) hc.localBinNames;
        in
        lib.optional (hasDuplicates hc.localBinNames) "hostContract.localBinNames contains duplicates"
        ++ map (b: "localBinNames missing ${b}") missing
        ++ map (b: "localBinNames lists unknown entry ${b}") extra
        ++ lib.optional (!(builtins.elem "runner-up" hc.localBinNames)) "localBinNames missing runner-up"
    );

  failedAssertions = doc: facts:
    builtins.filter (a: !a.assertion) (evalSystem doc facts).assertions;

  factOptionProblems = hc:
    let
      entries = hc.requiredFactsByOption or { };
      allDisabled = lib.foldl' lib.recursiveUpdate { } (map optionDisableDoc (builtins.attrNames entries));
      emptyFactsFailed = failedAssertions allDisabled { };
    in
    lib.optional (emptyFactsFailed != [ ])
      "empty facts failed with requiredFactsByOption disabled: ${lib.concatMapStringsSep ", " (a: a.message) emptyFactsFailed}"
    ++ lib.concatLists (lib.mapAttrsToList (opt: facts:
      lib.concatMap (fact:
        let
          droppedFacts = builtins.removeAttrs fullFacts [ fact ];
          enabledFailed = failedAssertions { } droppedFacts;
          disabledFailed = failedAssertions (optionDisableDoc opt) droppedFacts;
        in
        lib.optional (!(lib.any (a: lib.hasInfix fact a.message) enabledFailed))
          "missing fact ${fact} did not fail with ${opt} enabled"
        ++ lib.optional (disabledFailed != [ ])
          "missing fact ${fact} failed with ${opt} disabled: ${lib.concatMapStringsSep ", " (a: a.message) disabledFailed}"
      ) facts
    ) entries);

  expectProblem = name: needle: msgs:
    if lib.any (lib.hasInfix needle) msgs then true
    else throw "fleet-compat self-test '${name}' expected '${needle}', got: ${builtins.toJSON msgs}";

  selfTestsOk =
    expectProblem "missing-field" "missing hostContract field localBinNames"
      (contractProblems (builtins.removeAttrs hostContract [ "localBinNames" ]) actualLocalBins actualDefaultOnOptions)
    && expectProblem "wrong-version" "contractVersion must be 1"
      (contractProblems (hostContract // { contractVersion = 2; }) actualLocalBins actualDefaultOnOptions)
    && expectProblem "missing-bin" "localBinNames missing runner-up"
      (contractProblems (hostContract // { localBinNames = lib.remove "runner-up" hostContract.localBinNames; }) actualLocalBins actualDefaultOnOptions)
    && expectProblem "extra-bin" "localBinNames lists unknown entry bogus-bin"
      (contractProblems (hostContract // { localBinNames = hostContract.localBinNames ++ [ "bogus-bin" ]; }) actualLocalBins actualDefaultOnOptions)
    && expectProblem "missing-default" "defaultOnOptions missing crewship.keySweep.enable"
      (contractProblems (hostContract // { defaultOnOptions = lib.remove "crewship.keySweep.enable" hostContract.defaultOnOptions; }) actualLocalBins actualDefaultOnOptions)
    && expectProblem "extra-default" "defaultOnOptions lists non-default option crewship.fake.enable"
      (contractProblems (hostContract // { defaultOnOptions = hostContract.defaultOnOptions ++ [ "crewship.fake.enable" ]; }) actualLocalBins actualDefaultOnOptions)
    && expectProblem "missing-opt-fact-caught" "did not fail with fleet.memory_caps.enabled enabled"
      (factOptionProblems (hostContract // { requiredFactsByOption = { "fleet.memory_caps.enabled" = [ "processor_vcpus" ]; }; }));

  allProblems =
    contractProblems hostContract actualLocalBins actualDefaultOnOptions
    ++ factOptionProblems hostContract;
in
assert selfTestsOk;
assert allProblems == [ ] || throw "Crewship fleet-compat check failed: ${lib.concatStringsSep "; " allProblems}";
pkgs.runCommand "crewship-fleet-compat" { } ''
  printf '%s\n' ${lib.escapeShellArgs (map (b: "bin:${b}") actualLocalBins)} > $out
  printf '%s\n' ${lib.escapeShellArgs (map (o: "default:${o}") actualDefaultOnOptions)} >> $out
''
