# Homelab-Images

Zentrales Repository für selbst gebaute Container-Images des Homelabs.

Dieses Repository ist strikt von dem GitOps-Repository
[`CrystalMethod/homelab`](https://github.com/CrystalMethod/homelab) getrennt:
Hier entstehen und werden Images veröffentlicht, dort wird nur noch auf die
fertigen, gepinnten Images referenziert. Dadurch trennt sich die
Image-Herstellung (dieses Repo, eigene Build-Pipeline) von der Bereitstellung
(GitOps-Repo, `image:`-Referenz).

## Derzeitige Images

### `jupyterhub`

JupyterHub-Laufzeitimage im Verzeichnis [`jupyterhub/`](jupyterhub/). Es enthält
die Notebook-Basis sowie JupyterHub, OAuthenticator, DockerSpawner und
JupyterLab-Git.

**Konfiguration ist bewusst nicht im Image:** Die `jupyterhub_config.py` wird
vom GitOps-Repository verwaltet und zur Laufzeit in den Container eingebunden.
Dadurch erfordert eine Konfigurationsänderung keinen Image-Neubau.

### `code-mode-mcp`

Generischer FastMCP-CodeMode-Gateway im Verzeichnis
[`code-mode-mcp/`](code-mode-mcp/). Er bündelt die in der Konfiguration
genannten MCP-Upstreams hinter CodeMode-Discovery und Sandbox-Ausführung.
Die Upstream-Liste ist nicht im Image enthalten, sie kommt zur Laufzeit aus
der Konfigurationsdatei.

**Konfiguration ist bewusst nicht im Image:** Beim Start liest der Container
eine YAML- oder JSON-Datei im nativen FastMCP-`mcpServers`-Format. Der Pfad
steht in `CODE_MODE_MCP_CONFIG_FILE`, Standard ist `/config/config.yaml`.
Die Datei wird in den Container gemountet; eine Konfigurationsänderung
erfordert keinen Image-Neubau.

```yaml
mcpServers:
  example:
    url: http://example.internal/mcp
    transport: http        # http | sse | streamable-http | stdio
    headers:
      Authorization: Bearer ${EXAMPLE_TOKEN}
```

Platzhalter `${NAME}` und `${NAME:-default}` werden aus Umgebungsvariablen
aufgelöst; fehlt eine Variable ohne Default, schlägt der Start fehl.
Alternativ zu HTTP kann ein Upstream mit `transport: stdio` an ein vom
Betreiber bereitgestelltes Binary angebunden werden; das Binary ist nicht
Teil des Images.

Der Server läuft standardmäßig als HTTP-Endpunkt auf `:8080/mcp` (Host
`0.0.0.0`) und stellt die CodeMode-Werkzeuge `search`, `get_schema` und
`execute` bereit. `execute` führt Skripte in einer Monty-Sandbox aus, nicht
in einer vollständigen Python-Interpreter-Sitzung. Zusätzlich gibt es:

- `GET /health`: Liveness, der Prozess und der Gateway laufen
- `GET /ready`: Readiness, statische Konfiguration ohne Upstream-Probes

Es darf ausschließlich vertrauenswürdige Betreiber-Konfiguration eingesetzt
werden, und der Dienst sollte nie ungeschützt direkt exponiert werden: Das
Image bringt keine Authentifizierung mit, und `execute` führt Sandbox-Code
aus. Details zur betriebenen Instanz: [AI-Ops CodeMode MCP im GitOps-Repository](https://github.com/CrystalMethod/homelab/blob/main/apps/litellm/README.md#ai-ops-code-mode-mcp).

## Build und Release

CI (`.github/workflows/build-jupyterhub.yaml`) baut Multi-Arch-Images
(`linux/amd64`, `linux/arm64`) und pusht sie nach
`ghcr.io/crystalmethod/jupyterhub` mit den Tags:

- `latest` – bei Änderungen am Standard-Branch `main`
- `<sha>` – Git-SHA des Commits
- semantische Version beim Tag `jupyterhub-<version>` (z.B. `jupyterhub-6.1.1`)

Einen Release erzeugen (baut und pusht zusätzlich versionierte Tags):

```bash
git tag "jupyterhub-6.1.1"
git push origin "jupyterhub-6.1.1"
```

Das GitOps-Repository referenziert das fertige Image Digest-gepinnt, z.B.:

```yaml
image: ghcr.io/crystalmethod/jupyterhub:6.1.1@sha256:<digest>
```

### `code-mode-mcp`

`code-mode-mcp` folgt derselben Konvention mit eigenem Workflow und eigenem
Tag-Präfix: CI validiert den Build auf ARM64 (`linux/arm64`) und pusht nach
`ghcr.io/crystalmethod/code-mode-mcp`. Einen Release erzeugen:

```bash
git tag "code-mode-mcp-0.1.0"
git push origin "code-mode-mcp-0.1.0"
```

Das Tag `code-mode-mcp-0.1.0` erzeugt das Image
`ghcr.io/crystalmethod/code-mode-mcp:0.1.0`. Das GitOps-Repository
referenziert das veröffentlichte Image Digest-gepinnt; ein Deployment ist
mit dem Release nicht verbunden:

```yaml
image: ghcr.io/crystalmethod/code-mode-mcp:0.1.0@sha256:<digest>
```
