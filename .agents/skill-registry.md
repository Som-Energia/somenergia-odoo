# Skill Registry

Aquest registre permet descobrir les skills disponibles i injectar-ne les
regles compactes quan es delega feina. És independent de l'eina d'agents: la
font completa de cada comportament és el `SKILL.md` indicat.

## Skills disponibles

| Trigger | Skill | Path |
|---|---|---|
| Quan cal crear una branca nova | `git-branch` | [`.agents/skills/git-branch/SKILL.md`](skills/git-branch/SKILL.md) |
| Quan cal fer un commit | `git-commit` | [`.agents/skills/git-commit/SKILL.md`](skills/git-commit/SKILL.md) |
| Quan cal crear una pull request | `git-pr` | [`.agents/skills/git-pr/SKILL.md`](skills/git-pr/SKILL.md) |
| Quan cal executar tests d'un mòdul Odoo o filtrar-los per tags | `odoo-test` | [`.agents/skills/odoo-test/SKILL.md`](skills/odoo-test/SKILL.md) |

## Compact rules

Les regles següents resumeixen l'estat actual de les skills. Qualsevol canvi a
una skill s'ha de reflectir en aquest resum dins del mateix canvi.

### `git-branch`

- Format: `<TYPE>_<description>`; tipus admesos: `IMP`, `FIX`, `MOD`, `ADD`,
  `REF`, `TEST`, `DOCS` i `CI`.
- Descripció de 2 o 3 paraules en anglès i minúscules. El tipus, la descripció
  i totes les paraules de la descripció se separen amb guions baixos (`_`); el
  nom complet té un màxim de 50 caràcters.
- Abans de canviar de branca, revisar canvis preparats, no preparats i no
  versionats amb `git status --short --branch`. Si n'hi ha, aturar-se i
  confirmar-ne el tractament; no descartar-los, fer `stash` ni arrossegar-los
  sense confirmació.
- Detectar o validar la branca base amb `git remote show origin`; no assumir
  `main` o `master` si no és inequívoca.
- Actualitzar la base amb una cadena condicional de `git fetch origin`,
  `git switch <base_branch>`, verificació exacta de
  `git branch --show-current` i `git pull --ff-only origin <base_branch>`. No
  executar el pull si falla el switch o la verificació; qualsevol error del
  bloc interromp l'actualització. Si no es pot fer fast-forward, aturar-se i
  revisar l'historial sense forçar el pull.
- Crear la branca amb `git switch -c <TYPE>_<description>` i publicar-la amb
  `git push -u origin <branch_name>`.

### `git-commit`

- Format obligatori: `<emoji> <description>` segons
  [gitmoji.dev](https://gitmoji.dev/), font canònica del significat dels
  emojis, sense prefix textual com `feat:` o `fix:`.
- Descripció en anglès, imperativa i de 72 caràcters com a màxim.
- Revisar inicialment `git status --short`, `git diff` i `git diff --cached`;
  no descartar ni incloure canvis aliens i no utilitzar staging global.
- Si ja hi ha canvis preparats, aturar-se i demanar confirmació sense modificar
  l'índex ni desfer la selecció staged de l'usuari.
- Preparar explícitament només els fitxers de l'abast amb
  `git add <fitxer> [<fitxer> ...]`; si un fitxer barreja canvis de la tasca i
  aliens, usar `git add -p -- <fitxer>` només amb confirmació, o aturar-se si
  no es poden separar amb seguretat.
- Revisar `git diff --cached` i `git diff --cached --check` abans del commit; si
  hi ha canvis aliens preparats, aturar-se i demanar confirmació sense modificar
  l'índex.
- Executar només comprovacions aplicables configurades realment al repositori;
  no inventar ordres ni afirmar que una comprovació no executada ha passat.
- Crear el commit amb `git commit -m "<emoji> <description>"` i verificar-lo
  amb `git show --stat --oneline HEAD` i `git status --short`.

### `git-pr`

- La política canònica és [`.github/pull_request_template.md`](../.github/pull_request_template.md):
  la skill l'ha de llegir i seguir sense inventar requisits.
- Confirmar el remot i la branca base acordada o, si no s'ha indicat, detectar
  la branca per defecte amb GitHub; actualitzar `origin` abans de comparar.
- Abans de publicar: exigir un estat net i revisar commits, fitxers, estadística
  i diff complet contra `origin/<base>` amb la comparació correcta; executar
  `git diff --check origin/<base>...HEAD` i aturar-se davant canvis aliens.
- Executar només tests i checks disponibles i rellevants. Marcar amb `[x]`
  exclusivament els executats amb èxit, i enumerar explícitament els no
  executats o no aplicables amb el motiu.
- Títol clar i descriptiu en català, sense exigir emoji ni reproduir el nom o
  format de la branca; cos en català amb totes les seccions plenes.
- Enllaçar OpenProject quan existeixi una targeta; si no, enllaçar la incidència
  de GitHub corresponent.
- Afegir una etiqueta només si n'existeix una d'adequada. En editar, comparar
  les etiquetes actuals amb les disponibles, conservar i afegir només les
  adequades i retirar totes les obsoletes confirmades, encara que no en quedi
  cap; aturar-se si la titularitat o finalitat és dubtosa. Autoassignar la PR a
  l'autor que l'obre.
- Publicar després de validar; cercar només PRs obertes i aturar-se si manca
  `jq` o falla la consulta o el filtratge, sense confondre l'error amb zero
  coincidències. Actualitzar una PR únicament si el head coincideix exactament
  en owner, repositori i branca. Si no hi ha coincidència exacta, crear una PR
  nova amb la base explícita.
- Verificar al final base, commits, fitxers i metadades.

### `odoo-test`

- Activar l'entorn amb `pyenv activate odoo160` i definir `ODOO_ROOT` sense
  fixar rutes personals al repositori.
- Executar `python "$ODOO_ROOT/src/core/odoo-bin"` amb la configuració local,
  `--stop-after-init`, `--log-level=test`, la base de dades, `-u <module>` i
  `--test-enable`.
- Filtrar, quan calgui, amb `--test-tags "<spec1>,<spec2>"`; cada filtre té el
  format `[-][tag][/module][:class][.method]`.

## Convencions del projecte

| Document | Path | Contingut |
|---|---|---|
| Índex d'agents | [`AGENTS.md`](../AGENTS.md) | Punt d'entrada breu |
| Arquitectura | [`docs/arquitectura.md`](../docs/arquitectura.md) | Estructura i patrons d'Odoo 16 |
| Desenvolupament | [`docs/desenvolupament.md`](../docs/desenvolupament.md) | Estil, pràctiques a evitar i validació |
| Sincronització | [`docs/sincronitzacio-skills.md`](../docs/sincronitzacio-skills.md) | Divergències i control de skills comunes |

La documentació tècnica canònica és a `docs/`. `.github/` es reserva per a
configuració consumida directament per GitHub.
