#!/usr/bin/env python3
"""
Publica una versión del programa del depósito para que la PC del depósito la
instale sola. **Lo corre el responsable, en su máquina**: la firma pide la contraseña
de su clave, y sin esa firma la PC no instala nada (actualizador.py).

    python deposito/publicar_version.py --crear-clave      # una sola vez: la clave de firma del responsable
    python deposito/publicar_version.py                    # arma y firma; queda en una carpeta (no publica)
    python deposito/publicar_version.py --postgres         # arma, firma y publica en la base
    python deposito/publicar_version.py --postgres --nota "Sugerencias del agente"
    python deposito/publicar_version.py --postgres --permite-bajar   # volver a una versión anterior

Qué controla antes de firmar
----------------------------
- Que deposito/ no tenga cambios sin commitear: lo que se firma es un commit,
  y el manifiesto lleva su hash. Así cada versión instalada se encuentra en git.
- Que la versión de deposito.py sea más nueva que la última publicada (salvo
  --permite-bajar, que queda escrito y firmado en el manifiesto).
- Después de firmar, verifica la firma igual que la PC del depósito, contra
  linux/firmantes_autorizados.

La clave
--------
`--crear-clave` genera ~/.ssh/deposito_firma (ed25519) **con contraseña**,
y escribe la parte pública en linux/firmantes_autorizados, que va en
el repo y en el paquete. La privada no sale nunca de la máquina del responsable: no va al
ssh-agent, no va al gestor de contraseñas como archivo, no se copia. Si se
pierde, se crea otra y hay que reinstalar firmantes_autorizados en la PC del
depósito (es lo único que pide ir hasta ahí, o un sudo).
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
REPO = RAIZ.parent
sys.path.insert(0, str(RAIZ))

import empaquetar_linux as emp  # noqa: E402

NAMESPACE = "deposito"
FIRMANTE = "firmante@deposito"
CLAVE = Path.home() / ".ssh" / "deposito_firma"
FIRMANTES = RAIZ / "linux" / "firmantes_autorizados"

for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def numero(v):
    return tuple(int(p) for p in re.findall(r"\d+", v))


def crear_clave():
    if CLAVE.exists():
        raise SystemExit(f"Ya existe {CLAVE}. Si querés otra, borrala a mano antes (y avisá: "
                         "hay que reinstalar firmantes_autorizados en la PC del depósito).")
    CLAVE.parent.mkdir(parents=True, exist_ok=True)
    print("Te va a pedir una contraseña para la clave. Es la que vas a tipear cada vez que publiques.")
    print("No la dejes vacía: sin contraseña, cualquiera que use esta máquina puede firmar.")
    subprocess.run(["ssh-keygen", "-t", "ed25519", "-C", "firmante@deposito", "-f", str(CLAVE)], check=True)
    tipo, publica = Path(str(CLAVE) + ".pub").read_text().split()[:2]
    FIRMANTES.write_text(
        "# Quién puede firmar versiones del programa del depósito. La PC del depósito lo tiene en\n"
        "# /etc/deposito/firmantes_autorizados (de root) y solo instala lo que firme alguien de acá.\n"
        "# Es una clave pública: puede estar en el repo. La privada está solo en la máquina del responsable.\n"
        f'{FIRMANTE} namespaces="{NAMESPACE}" {tipo} {publica}\n', encoding="utf-8", newline="\n")
    print(f"\nClave creada: {CLAVE}")
    print(f"Parte pública en {FIRMANTES.relative_to(REPO)}: commitealo.")


def firmar(manifiesto):
    if not CLAVE.is_file():
        raise SystemExit(f"No está la clave de firma ({CLAVE}). Se crea con --crear-clave.")
    sig = Path(str(manifiesto) + ".sig")
    sig.unlink(missing_ok=True)
    print("Firmo el manifiesto: tipeá la contraseña de tu clave de firma.")
    subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(CLAVE), "-n", NAMESPACE, str(manifiesto)],
                   check=True)
    with open(manifiesto, "rb") as entrada:
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(FIRMANTES), "-I", FIRMANTE,
                            "-n", NAMESPACE, "-s", str(sig)], stdin=entrada, capture_output=True)
    if r.returncode != 0:
        raise SystemExit("La firma no verifica contra linux/firmantes_autorizados: ¿la clave es otra? "
                         + r.stderr.decode(errors="replace"))
    return sig


def conectar_pg():
    import psycopg2
    env = {}
    archivo = REPO / ".env"
    if archivo.is_file():
        for linea in archivo.read_text(encoding="utf-8-sig").splitlines():
            if "=" in linea and not linea.lstrip().startswith("#"):
                k, _, v = linea.partition("=")
                env[k.strip()] = v.strip().strip('"').strip("'")
    g = lambda k, d=None: os.getenv(k) or env.get(k) or d  # noqa: E731
    # Un rol propio, que solo agrega versiones (sql/actualizaciones.sql): no el de la PC del depósito.
    if not g("DEPOSITO_PUBLICA_PG_PASSWORD"):
        raise SystemExit("Falta DEPOSITO_PUBLICA_PG_PASSWORD en el .env del repo (la clave del "
                         "rol deposito_publica de sql/actualizaciones.sql).")
    return psycopg2.connect(host=g("PG_HOST"), port=g("PG_PORT", "5432"), dbname=g("PG_DB"),
                            user=g("DEPOSITO_PUBLICA_PG_USER", "deposito_publica"),
                            password=g("DEPOSITO_PUBLICA_PG_PASSWORD"), connect_timeout=15,
                            options="-c statement_timeout=30000 -c lock_timeout=5000")


def ultima_publicada(con):
    with con.cursor() as cur:
        cur.execute("SELECT version FROM deposito.version ORDER BY id DESC LIMIT 1")
        fila = cur.fetchone()
    return fila[0] if fila else None


def main():
    ap = argparse.ArgumentParser(description="Publica una versión firmada del programa del depósito")
    ap.add_argument("--crear-clave", action="store_true", help="crear la clave de firma (una sola vez)")
    ap.add_argument("--postgres", action="store_true", help="publicar en deposito.version de la base")
    ap.add_argument("--nota", default="", help="qué trae esta versión, en una línea")
    ap.add_argument("--permite-bajar", action="store_true",
                    help="la versión es más vieja que la instalada, y es a propósito")
    ap.add_argument("--salida", help="carpeta (por defecto dist/publicacion-<versión>)")
    ap.add_argument("--sin-git", action="store_true", help="no exigir deposito/ commiteado (solo para probar)")
    args = ap.parse_args()

    if args.crear_clave:
        return crear_clave()
    if not shutil.which("ssh-keygen"):
        raise SystemExit("Falta ssh-keygen (OpenSSH)")
    if not FIRMANTES.is_file():
        raise SystemExit("Falta linux/firmantes_autorizados: primero --crear-clave.")

    version = emp.version()
    commit = ""
    if not args.sin_git:
        sucio = git("status", "--porcelain", "--", "deposito")
        if sucio:
            raise SystemExit("deposito/ tiene cambios sin commitear: lo que se firma tiene que ser un commit.\n"
                             + sucio)
        commit = git("rev-parse", "HEAD")
    elif args.postgres:
        raise SystemExit("--sin-git no se puede usar con --postgres")

    con = None
    if args.postgres:
        con = conectar_pg()
        anterior = ultima_publicada(con)
        if anterior and numero(version) <= numero(anterior) and not args.permite_bajar:
            raise SystemExit(f"La última publicada es la {anterior} y deposito.py dice {version}. "
                             "Subí VERSION en deposito.py, o usá --permite-bajar si es a propósito.")

    salida = Path(args.salida or REPO / "dist" / f"publicacion-{version}")
    salida.mkdir(parents=True, exist_ok=True)
    paquete = emp.armar(salida)
    datos = paquete.read_bytes()
    manifiesto = {
        "app": "deposito",
        "version": version,
        "sha256": hashlib.sha256(datos).hexdigest(),
        "paquete": paquete.name,
        "publicado": datetime.now().astimezone().isoformat(timespec="seconds"),
        "permite_bajar": bool(args.permite_bajar),
        "commit": commit,
        "nota": args.nota,
    }
    ruta_m = salida / "manifiesto.json"
    ruta_m.write_text(json.dumps(manifiesto, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    sig = firmar(ruta_m)
    print(f"\nVersión {version} firmada · {len(datos) / 1024:.0f} KB · sha256 {manifiesto['sha256'][:16]}…")
    print(f"  {salida}")

    if con:
        with con, con.cursor() as cur:
            cur.execute("INSERT INTO deposito.version (version, manifiesto, firma, paquete, nota) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (version, ruta_m.read_bytes(), sig.read_bytes(), datos, args.nota))
            nuevo = cur.fetchone()[0]
        con.close()
        print(f"Publicada en la base (deposito.version id {nuevo}). La PC del depósito la trae en menos de "
              "15 minutos, cuando nadie esté tocando nada en los últimos 10.")
        print(f"Para marcarla en git:  git tag deposito-v{version} {commit[:12]}"
              f" && git push origin deposito-v{version}")
    else:
        print("No se publicó: para que la PC la instale, correr con --postgres.")


if __name__ == "__main__":
    main()
