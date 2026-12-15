#!/usr/bin/env python3
"""
Arma el paquete para instalar el programa del depósito en Linux Mint.

    python deposito/empaquetar_linux.py
    python deposito/empaquetar_linux.py --salida <carpeta>

Sale a dist/ (fuera de git), como deposito-linux-<versión>.tar.gz.
Se copia a la PC del depósito (pendrive o Drive), se descomprime y se corre
`bash linux/instalar.sh`.

- Lleva solo el programa, de una lista cerrada: nunca el .env. La clave de
  Odoo se escribe en la PC del depósito, al instalar.
- Los archivos de texto van con saltos de línea de Linux: un .sh con los de
  Windows (CRLF) no corre, y en esta máquina git los deja en CRLF.
- Los .sh y deposito.py van con permiso de ejecución: un .zip hecho en
  Windows los pierde, un .tar.gz no.
- El conector de la oficina (windows/conectar-oficina.cmd) va al revés: con
  saltos de línea de Windows, porque lo lee cmd. Va adentro del paquete (la PC
  del depósito lo ofrece para descargar en /conectar) y también suelto, al lado
  del .tar.gz, como «Conectar Oficina.cmd»: es el que se copia a la PC de
  la oficina por pendrive o por mail. No lleva ninguna clave.
"""

import argparse
import hashlib
import io
import re
import sys
import tarfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
REPO = RAIZ.parent
CARPETA = "deposito"

ARCHIVOS = [
    "deposito.py", "cliente_odoo.py", "pedidos.py", "estado.py", "hoja_pdf.py", "verificar.py",
    "conectar.py", "actualizador.py", "demo_odoo.py",
    "web/index.html", "web/app.css", "web/app.js", "web/icono.svg", "web/icono.ico",
    "linux/instalar.sh", "linux/desinstalar.sh", "linux/fijar-ip.sh", "linux/LEEME.txt",
    "windows/conectar-oficina.cmd",
    # La clave pública del firmante: el instalador la copia a /etc/deposito/ (desde la 1.1).
    "linux/firmantes_autorizados",
]
EJECUTABLES = {"deposito.py", "actualizador.py", "linux/instalar.sh", "linux/desinstalar.sh", "linux/fijar-ip.sh"}
TEXTO = {".py", ".sh", ".html", ".css", ".js", ".svg", ".txt"}
TEXTO_WINDOWS = {".cmd"}
CONECTOR = "Conectar Oficina.cmd"
# Una clave de API de Odoo escrita en algún archivo: si aparece, no se arma el paquete.
CLAVE_ESCRITA = re.compile(rb"ODOO_API_KEY\s*=\s*[0-9a-fA-F]{20,}")

for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def version():
    texto = (RAIZ / "deposito.py").read_text(encoding="utf-8")
    return re.search(r'^VERSION = "([^"]+)"', texto, re.M).group(1).replace(" ", "-")


def armar(salida):
    """Arma el .tar.gz y el conector suelto en `salida`. Devuelve la ruta del paquete.
    Lo usa también publicar_version.py."""
    salida = Path(salida)
    salida.mkdir(parents=True, exist_ok=True)
    ruta = salida / f"deposito-linux-{version()}.tar.gz"
    ahora = int(time.time())

    contenido = []
    for rel in ARCHIVOS:
        if not (RAIZ / rel).is_file():
            raise SystemExit(f"Falta {rel}." + (" Se crea con: python deposito/publicar_version.py --crear-clave"
                                                if rel.endswith("firmantes_autorizados") else ""))
        datos = (RAIZ / rel).read_bytes()
        if CLAVE_ESCRITA.search(datos):
            raise SystemExit(f"{rel} tiene una clave de API escrita: no armo el paquete.")
        if Path(rel).suffix in TEXTO:
            datos = datos.replace(b"\r\n", b"\n")
        elif Path(rel).suffix in TEXTO_WINDOWS:
            datos = datos.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        contenido.append((rel, datos, 0o755 if rel in EJECUTABLES else 0o644))
    # El LEEME también arriba de todo, que es lo primero que se ve al descomprimir.
    contenido.append(("LEEME.txt", (RAIZ / "linux" / "LEEME.txt").read_bytes().replace(b"\r\n", b"\n"), 0o644))

    with tarfile.open(ruta, "w:gz", format=tarfile.PAX_FORMAT) as tar:
        for carpeta in ("", "/web", "/linux", "/windows"):
            info = tarfile.TarInfo(CARPETA + carpeta)
            info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, ahora
            tar.addfile(info)
        for rel, datos, modo in contenido:
            info = tarfile.TarInfo(f"{CARPETA}/{rel}")
            info.size, info.mode, info.mtime = len(datos), modo, ahora
            tar.addfile(info, io.BytesIO(datos))

    # El conector, suelto: es el que se copia a la PC de la oficina.
    conector = salida / CONECTOR
    conector.write_bytes(next(d for rel, d, _ in contenido if rel == "windows/conectar-oficina.cmd"))

    return ruta


def main():
    ap = argparse.ArgumentParser(description="Paquete del programa del depósito para Linux Mint")
    ap.add_argument("--salida", default=str(REPO / "dist"))
    args = ap.parse_args()

    ruta = armar(args.salida)
    conector = Path(args.salida) / CONECTOR
    contenido = ARCHIVOS + ["LEEME.txt"]
    sha = hashlib.sha256(ruta.read_bytes()).hexdigest()
    print(f"Paquete: {ruta}")
    print(f"  {len(contenido)} archivos · {ruta.stat().st_size / 1024:.0f} KB · sha256 {sha[:16]}…")
    print("  En la PC del depósito: descomprimir y correr  bash linux/instalar.sh")
    print(f"Conector de la oficina: {conector}")
    print("  En la PC de la oficina: doble clic, y en la PC del depósito tocar «Permitir»")


if __name__ == "__main__":
    main()
