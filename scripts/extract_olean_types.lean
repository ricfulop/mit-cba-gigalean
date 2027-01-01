/-
GigaLean Compiled `.olean` Elaborated Type Extractor (Lean 4)

Walks one or more compiled `.olean` modules via `Lean.importModules`, inspects
the kernel `Environment.constants`, and emits one JSON object per line (JSONL)
containing:
  - `name`, `short_name`, `module`, `kind`
  - `elaborated_type`: pretty-printed elaborated kernel type
  - `conclusion`: elaborated conclusion after stripping leading `∀` binders
  - `const_deps`: sorted deduplicated kernel constants referenced in the type
  - `conclusion_const_deps`: kernel constants referenced in the conclusion
  - `binder_arity`, `is_prop`, `is_private`, `sorry_free`
  - `repo`, `commit_sha`, `toolchain`

Usage:
  lean --run scripts/extract_olean_types.lean -- \
    --module Init.Data.Nat.Gcd \
    --repo leanprover/lean4 \
    --toolchain leanprover/lean4:v4.37.1 \
    [--search-path /path/to/.lake/build/lib/lean] \
    [--include-deps] \
    [--out /path/to/out.jsonl]
-/

import Lean

open Lean Meta

structure ExtractConfig where
  modules : List Name := []
  searchPaths : List System.FilePath := []
  sysroot : Option System.FilePath := none
  repo : String := ""
  commitSha : String := ""
  toolchain : String := ""
  outPath : Option System.FilePath := none
  includeDeps : Bool := false
  includeInternal : Bool := false
  maxDecls : Nat := 0

private def parseArgs (args : List String) : IO ExtractConfig := do
  let rec loop (cfg : ExtractConfig) : List String → IO ExtractConfig
    | [] => pure cfg
    | "--module" :: m :: rest =>
      loop { cfg with modules := cfg.modules ++ [m.toName] } rest
    | "--search-path" :: p :: rest =>
      loop { cfg with searchPaths := cfg.searchPaths ++ [System.FilePath.mk p] } rest
    | "--sysroot" :: s :: rest =>
      loop { cfg with sysroot := some (System.FilePath.mk s) } rest
    | "--repo" :: r :: rest =>
      loop { cfg with repo := r } rest
    | "--commit" :: c :: rest =>
      loop { cfg with commitSha := c } rest
    | "--toolchain" :: t :: rest =>
      loop { cfg with toolchain := t } rest
    | "--out" :: o :: rest =>
      loop { cfg with outPath := some (System.FilePath.mk o) } rest
    | "--include-deps" :: rest =>
      loop { cfg with includeDeps := true } rest
    | "--include-internal" :: rest =>
      loop { cfg with includeInternal := true } rest
    | "--max-decls" :: n :: rest =>
      match n.toNat? with
      | some k => loop { cfg with maxDecls := k } rest
      | none => throw <| IO.userError s!"Invalid --max-decls value: {n}"
    | "--" :: rest => loop cfg rest
    | flag :: rest =>
      if flag.startsWith "-" then
        throw <| IO.userError s!"Unknown flag: {flag}"
      else
        loop { cfg with modules := cfg.modules ++ [flag.toName] } rest
  loop {} args

private def hasSubstr (s sub : String) : Bool :=
  (s.splitOn sub).length > 1

private def isCompilerAux (env : Environment) (n : Name) : Bool :=
  if n.isInternal then
    true
  else if isAuxRecursor env n || isNoConfusion env n then
    true
  else
    let s := n.toString
    hasSubstr s "._closed_"
    || hasSubstr s "._cstage"
    || hasSubstr s "._sunfold"
    || hasSubstr s "._eq_"
    || hasSubstr s ".match_"
    || hasSubstr s ".proof_"
    || hasSubstr s "._redArg"
    || (hasSubstr s "._private."
       && (hasSubstr s ".match_" || hasSubstr s ".proof_"))

private def normalizeWhitespace (s : String) : String :=
  let parts := (s.replace "\n" " ").replace "\r" " " |>.splitOn " "
  String.intercalate " " (parts.filter (fun p => !p.isEmpty))

private def declKind (env : Environment) (n : Name) (cinfo : ConstantInfo) : Option String :=
  match cinfo with
  | .thmInfo _ => some "theorem"
  | .axiomInfo _ => some "axiom"
  | .opaqueInfo _ => some "opaque"
  | .defnInfo _ => some "def"
  | .inductInfo _ =>
    if isClass env n then
      some "class"
    else if isStructure env n then
      some "structure"
    else
      some "inductive"
  | .ctorInfo _ => none
  | .recInfo _ => none
  | .quotInfo _ => none

private def cleanDisplayName (n : Name) : String :=
  match privateToUserName? n with
  | some u => u.toString
  | none => n.toString

private def shortNameOf (displayName : String) : String :=
  match (displayName.splitOn ".").reverse with
  | h :: _ => h
  | [] => displayName

private def sortedUniqueNames (arr : Array Name) : Array String :=
  let strs := arr.foldl (init := (#[] : Array String)) fun acc n =>
    if n.isInternal then acc
    else acc.push (cleanDisplayName n)
  let sorted := strs.qsort (· < ·)
  sorted.foldl (init := (#[] : Array String)) fun acc s =>
    if acc.back? == some s then acc else acc.push s

private def hasSorryInInfo (cinfo : ConstantInfo) : Bool :=
  if cinfo.type.hasSorry then
    true
  else
    match cinfo.value? with
    | some v => v.hasSorry || (v.getUsedConstants.any (fun c => c == ``sorryAx))
    | none => false

private def countForallBinders : Expr → Nat
  | .forallE _ _ body _ => 1 + countForallBinders body
  | _ => 0

private def stripForallBody : Expr → Expr
  | .forallE _ _ body _ => stripForallBody body
  | e => e

private def extractOne (env : Environment) (modName : Name) (n : Name) (cinfo : ConstantInfo) (cfg : ExtractConfig) : IO (Option Json) := do
  let some kind := declKind env n cinfo | return none
  let isPriv := isPrivateName n
  let displayName := cleanDisplayName n
  let shortN := shortNameOf displayName
  let sorryFree := !hasSorryInInfo cinfo
  let arity := countForallBinders cinfo.type
  let typeConsts := sortedUniqueNames cinfo.type.getUsedConstants
  let rawConcl := stripForallBody cinfo.type
  let conclConsts := sortedUniqueNames rawConcl.getUsedConstants

  let opts := Options.empty
    |>.setBool `pp.notation true
    |>.setBool `pp.universes false
    |>.setBool `pp.explicit false
    |>.setBool `pp.fullNames false

  let metaAction : MetaM (String × String × Bool) := do
    let tyFmt ← ppExpr cinfo.type
    let tyStr := normalizeWhitespace tyFmt.pretty
    let isP ← try isProp cinfo.type catch _ => pure (kind == "theorem")
    let conclStr ← forallTelescope cinfo.type fun _ body => do
      let cFmt ← ppExpr body
      pure (normalizeWhitespace cFmt.pretty)
    pure (tyStr, conclStr, isP)

  let coreCtx : Core.Context := {
    fileName := s!"{modName}.lean"
    fileMap := FileMap.ofString ""
    options := opts
    maxHeartbeats := 200000
  }
  let coreState : Core.State := { env := env }
  let (tyStr, conclStr, isP) ←
    try
      let ((res, _), _) ← (metaAction.run).toIO coreCtx coreState
      pure res
    catch _ =>
      pure (normalizeWhitespace (toString cinfo.type), normalizeWhitespace (toString rawConcl), kind == "theorem")

  let recJson : Json := Json.mkObj [
    ("name", Json.str displayName),
    ("short_name", Json.str shortN),
    ("module", Json.str modName.toString),
    ("kind", Json.str kind),
    ("elaborated_type", Json.str tyStr),
    ("conclusion", Json.str conclStr),
    ("const_deps", Json.arr (typeConsts.map Json.str)),
    ("conclusion_const_deps", Json.arr (conclConsts.map Json.str)),
    ("binder_arity", Json.num arity),
    ("is_prop", Json.bool isP),
    ("is_private", Json.bool isPriv),
    ("sorry_free", Json.bool sorryFree),
    ("repo", Json.str cfg.repo),
    ("commit_sha", Json.str cfg.commitSha),
    ("toolchain", Json.str cfg.toolchain)
  ]
  return some recJson

unsafe def main (args : List String) : IO Unit := do
  let cfg ← parseArgs args
  if cfg.modules.isEmpty then
    throw <| IO.userError "Usage: lean --run scripts/extract_olean_types.lean -- --module <ModName> [--search-path <dir>] [--repo <owner/repo>] [--out <file.jsonl>]"

  enableInitializersExecution
  let sysroot ← match cfg.sysroot with
    | some s => pure s
    | none => findSysroot
  initSearchPath sysroot
  if !cfg.searchPaths.isEmpty then
    searchPathRef.modify fun sp => cfg.searchPaths ++ sp
  let imports := cfg.modules.toArray.map fun m => { module := m : Import }
  let env ← importModules imports {} 0 (loadExts := true)

  let header := env.header
  let targetModSet : Std.HashSet Name :=
    cfg.modules.foldl (init := {}) fun acc m => acc.insert m

  let modNames := header.moduleNames
  let modData := header.moduleData
  let stream : IO.FS.Stream ← match cfg.outPath with
    | some p =>
      if let some parent := p.parent then
        IO.FS.createDirAll parent
      let h ← IO.FS.Handle.mk p IO.FS.Mode.write
      pure (IO.FS.Stream.ofHandle h)
    | none => IO.getStdout

  let mut emitted : Nat := 0
  for idx in [:modNames.size] do
    let mName := modNames[idx]!
    if cfg.includeDeps || targetModSet.contains mName then
      let mData := modData[idx]!
      for cName in mData.constNames do
        if cfg.maxDecls > 0 && emitted >= cfg.maxDecls then
          break
        if cfg.includeInternal || !isCompilerAux env cName then
          if let some cinfo := env.find? cName then
            if let some j ← extractOne env mName cName cinfo cfg then
              stream.putStrLn j.compress
              emitted := emitted + 1
    if cfg.maxDecls > 0 && emitted >= cfg.maxDecls then
      break
  stream.flush
