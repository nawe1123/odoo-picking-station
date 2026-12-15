#!/usr/bin/env python3
"""
Actualizador del programa del depósito. Corre en la PC del
depósito y trae las versiones nuevas sin que nadie vaya hasta ahí, pero
**solo instala lo que firmó el responsable**.

    python3 actualizador.py               # lo que corre el temporizador cada 15 minutos
    python3 actualizador.py --estado      # qué versión hay instalada y qué hay publicada (no instala)
    python3 actualizador.py --forzar      # instala sin esperar a que el depósito esté quieto
    python3 actualizador.py --version     # la versión de este actualizador
    python3 actualizador.py --autoprueba  # los casos, en una carpeta temporal

Cómo decide
-----------
1. Busca la última publicación en el origen (DEPOSITO_ACTUALIZAR_ORIGEN):
   `postgres` (la tabla deposito.version de la base) o `carpeta:<ruta>`. Sin
   origen, no hace nada.
2. Verifica la firma del manifiesto con `ssh-keygen -Y verify`, contra
   /etc/deposito/firmantes_autorizados. Ese archivo lo deja el instalador
   con sudo: el usuario del depósito no lo puede cambiar, así que un programa
   que corra con ese usuario tampoco puede agregarse como firmante.
3. Controla que el paquete sea el que dice el manifiesto (sha256), que la
   versión de adentro sea la del manifiesto, y que la publicación sea más nueva
   que la última aplicada. Bajar de versión solo se hace si el manifiesto lo
   dice (`permite_bajar`), y ese manifiesto también va firmado.
4. Espera a que el depósito esté quieto: nadie tocó nada en los últimos
   DEPOSITO_ACTUALIZAR_QUIETO_MIN minutos (10). Lo que se tildó queda en la
   base, así que un reinicio no pierde nada, pero no corta a nadie a la mitad.
5. Instala: la versión de ahora pasa a app.anterior, la nueva a app, reinicia el
   servicio y comprueba que conteste con la versión nueva. Si no contesta en
   40 segundos, vuelve sola a la anterior.
6. Deja el resultado en actualizaciones.log y, con origen postgres, en
   deposito.instalacion, que es lo que puede leer un monitor para avisar.

No importa nada del programa: se reemplaza a sí mismo junto con la app, y si
importara un módulo de la carpeta que está cambiando podría quedar a medias.
"""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

VERSION_ACTUALIZADOR = "1"
APP_ID = "deposito"
NAMESPACE = "deposito"          # el -n de ssh-keygen: una firma de otra cosa no sirve acá
CARPETA_PAQUETE = "deposito"
SERVICIO = "deposito.service"
FIRMANTES = Path("/etc/deposito/firmantes_autorizados")
ES_WINDOWS = os.name == "nt"

for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class Rechazo(Exception):
    """La publicación no se instala: firma, paquete o versión no cierran."""


# ------------------------------------------------------------------ utilidades

def ahora():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def numero_version(texto):
    partes = re.findall(r"\d+", texto or "")
    if not partes:
        raise Rechazo(f"versión ilegible: {texto!r}")
    return tuple(int(p) for p in partes)


def version_en(carpeta):
    """La versión que dice deposito.py en esa carpeta, o None."""
    archivo = Path(carpeta) / "deposito.py"
    if not archivo.is_file():
        return None
    m = re.search(r'^VERSION = "([^"]+)"', archivo.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def cargar_env(ruta):
    datos = {}
    if not ruta or not Path(ruta).is_file():
        return datos
    for linea in Path(ruta).read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, _, valor = linea.partition("=")
        datos[clave.strip()] = valor.strip().strip('"').strip("'")
    return datos


def carpetas():
    datos = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_ID
    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / APP_ID
    return datos, config


# ------------------------------------------------------------------ la firma

def verificar_firma(manifiesto, firma, firmantes, exigir_protegido=True):
    """Devuelve quién firmó, o levanta Rechazo. `manifiesto` y `firma` son bytes."""
    firmantes = Path(firmantes)
    if not firmantes.is_file():
        raise Rechazo(f"no está la lista de firmantes ({firmantes}): sin ella no se instala nada")
    if exigir_protegido and not ES_WINDOWS:
        st = firmantes.stat()
        if st.st_uid != 0 or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise Rechazo(f"{firmantes} tiene que ser de root y no escribible por otros")
    keygen = shutil.which("ssh-keygen")
    if not keygen:
        raise Rechazo("falta ssh-keygen (paquete openssh-client)")
    with tempfile.TemporaryDirectory() as tmp:
        ruta_firma = Path(tmp) / "manifiesto.sig"
        ruta_firma.write_bytes(firma)
        r = subprocess.run([keygen, "-Y", "find-principals", "-f", str(firmantes), "-s", str(ruta_firma)],
                           capture_output=True, timeout=30)
        quienes = [q for q in r.stdout.decode(errors="replace").split() if q]
        if r.returncode != 0 or not quienes:
            raise Rechazo("la firma no es de nadie autorizado")
        for quien in quienes:
            v = subprocess.run([keygen, "-Y", "verify", "-f", str(firmantes), "-I", quien,
                                "-n", NAMESPACE, "-s", str(ruta_firma)],
                               input=manifiesto, capture_output=True, timeout=30)
            if v.returncode == 0:
                return quien
        raise Rechazo("la firma no corresponde a este manifiesto (¿lo cambiaron después de firmar?)")


def revisar_publicacion(manifiesto_bytes, paquete, instalada, ultima_aplicada):
    """Controla el manifiesto ya verificado contra el paquete y contra lo instalado.
    Devuelve el manifiesto como dict, o None si no hay nada que hacer."""
    try:
        m = json.loads(manifiesto_bytes)
    except ValueError:
        raise Rechazo("el manifiesto no es JSON")
    if m.get("app") != APP_ID:
        raise Rechazo(f"el manifiesto es de otra app: {m.get('app')!r}")
    for campo in ("version", "sha256", "publicado"):
        if not m.get(campo):
            raise Rechazo(f"al manifiesto le falta {campo}")
    if ultima_aplicada and m["publicado"] <= ultima_aplicada:
        return None  # ya aplicada, o una publicación vieja que alguien volvió a poner
    if hashlib.sha256(paquete).hexdigest() != m["sha256"]:
        raise Rechazo("el paquete no es el que firmó el manifiesto (sha256 distinto)")
    nueva, actual = numero_version(m["version"]), numero_version(instalada or "0")
    if nueva == actual:
        return None
    if nueva < actual and not m.get("permite_bajar"):
        raise Rechazo(f"la {m['version']} es más vieja que la instalada ({instalada}) "
                      "y el manifiesto no dice permite_bajar")
    return m


def extraer(paquete, destino):
    """Descomprime el .tar.gz en `destino`, sin dejar que nada salga de ahí.
    Devuelve la carpeta del programa."""
    with tarfile.open(fileobj=io.BytesIO(paquete), mode="r:gz") as tar:
        miembros = tar.getmembers()
        for x in miembros:
            nombre = x.name
            if (nombre.startswith(("/", "\\")) or ".." in Path(nombre).parts
                    or not (nombre == CARPETA_PAQUETE or nombre.startswith(CARPETA_PAQUETE + "/"))):
                raise Rechazo(f"el paquete trae una ruta no permitida: {nombre}")
            if not (x.isfile() or x.isdir()):
                raise Rechazo(f"el paquete trae algo que no es archivo ni carpeta: {nombre}")
        for x in miembros:
            ruta = Path(destino) / x.name
            if x.isdir():
                ruta.mkdir(parents=True, exist_ok=True)
                continue
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(tar.extractfile(x).read())
            if not ES_WINDOWS:
                os.chmod(ruta, 0o755 if x.mode & 0o111 else 0o644)
    carpeta = Path(destino) / CARPETA_PAQUETE
    if not (carpeta / "deposito.py").is_file():
        raise Rechazo("el paquete no trae deposito.py")
    return carpeta


# ------------------------------------------------------------------ orígenes

class OrigenCarpeta:
    """Una carpeta con manifiesto.json, manifiesto.json.sig y el .tar.gz que nombra.
    Sirve para probar, y como plan B (un pendrive)."""

    def __init__(self, ruta):
        self.ruta = Path(ruta)

    def ultima(self):
        m = self.ruta / "manifiesto.json"
        if not m.is_file():
            return None
        manifiesto = m.read_bytes()
        firma = (self.ruta / "manifiesto.json.sig").read_bytes()
        nombre = json.loads(manifiesto).get("paquete") or ""
        paquete = (self.ruta / Path(nombre).name).read_bytes()
        return {"id": None, "manifiesto": manifiesto, "firma": firma, "paquete": paquete}

    def informar(self, **_):
        pass


class OrigenPostgres:
    """La tabla deposito.version de la base (sql/actualizaciones.sql). El rol de la
    PC solo la puede leer; escribe únicamente en deposito.instalacion."""

    def __init__(self, env):
        try:
            import psycopg2  # noqa: F401
        except ImportError:
            raise SystemExit("Falta psycopg2: sudo apt install python3-psycopg2")
        self.env = env

    def _conectar(self):
        import psycopg2
        e = self.env
        return psycopg2.connect(host=e.get("DEPOSITO_PG_HOST"), port=e.get("DEPOSITO_PG_PORT", "5432"),
                                dbname=e.get("DEPOSITO_PG_DB", "deposito"),
                                user=e.get("DEPOSITO_PG_USER", "deposito_pc"),
                                password=e.get("DEPOSITO_PG_PASSWORD"), connect_timeout=10,
                                options="-c statement_timeout=30000")

    def ultima(self):
        with self._conectar() as c, c.cursor() as cur:
            cur.execute("SELECT id, manifiesto, firma, paquete FROM deposito.version "
                        "ORDER BY id DESC LIMIT 1")
            fila = cur.fetchone()
        if not fila:
            return None
        return {"id": fila[0], "manifiesto": bytes(fila[1]), "firma": bytes(fila[2]),
                "paquete": bytes(fila[3])}

    def informar(self, version_id, version, anterior, resultado, detalle, firmante):
        try:
            with self._conectar() as c, c.cursor() as cur:
                cur.execute("INSERT INTO deposito.instalacion (version_id, version, anterior, resultado, "
                            "detalle, firmante, host) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (version_id, version, anterior, resultado, (detalle or "")[:500], firmante,
                             os.uname().nodename if hasattr(os, "uname") else ""))
        except Exception as e:  # informar no puede frenar nada: queda en el log local
            registrar(f"no pude informar a Postgres: {e}")


def origen_de(env):
    valor = (os.environ.get("DEPOSITO_ACTUALIZAR_ORIGEN") or env.get("DEPOSITO_ACTUALIZAR_ORIGEN") or "").strip()
    if not valor:
        return None
    if valor == "postgres":
        return OrigenPostgres(env)
    if valor.startswith("carpeta:"):
        return OrigenCarpeta(valor[len("carpeta:"):])
    raise SystemExit(f"DEPOSITO_ACTUALIZAR_ORIGEN no se entiende: {valor!r}")


# ------------------------------------------------------------------ el servicio

_LOG = None


def registrar(texto):
    linea = f"{ahora()} {texto}"
    print(linea)
    if _LOG:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(linea + "\n")


def ping(puerto):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/api/ping", timeout=2) as r:
            return json.loads(r.read())
    except Exception:
        return None


def minutos_quieto(puerto):
    """Minutos desde la última acción en el programa. None si no lo sabe (programa
    caído o anterior a la 1.1): en ese caso no hay a quién cortar."""
    datos = ping(puerto) or {}
    seg = datos.get("segundos_sin_accion")
    return None if seg is None else seg / 60


class Servicio:
    """Lo que toca el sistema. En la autoprueba se reemplaza por uno de mentira."""

    def __init__(self, puerto):
        self.puerto = puerto

    def reiniciar(self):
        subprocess.run(["systemctl", "--user", "restart", SERVICIO], capture_output=True, timeout=60)

    def version_corriendo(self, esperar=40):
        limite = time.time() + esperar
        while time.time() < limite:
            datos = ping(self.puerto)
            if datos and datos.get("app") == APP_ID:
                return datos.get("version")
            time.sleep(1)
        return None


# ------------------------------------------------------------------ instalar

def instalar(carpeta_nueva, app, version, servicio):
    """Cambia app por la nueva y comprueba que arranque. Devuelve (ok, detalle).
    Si la nueva no contesta, vuelve sola a la anterior."""
    app = Path(app)
    anterior = app.with_name("app.anterior")
    fallida = app.with_name("app.fallida")
    # El actualizador nuevo tiene que poder arrancar: si no, la próxima actualización no llega nunca.
    r = subprocess.run([sys.executable, str(Path(carpeta_nueva) / "actualizador.py"), "--version"],
                       capture_output=True, timeout=30)
    if r.returncode != 0:
        return False, "el actualizador de la versión nueva no arranca: no instalo"
    shutil.rmtree(anterior, ignore_errors=True)
    shutil.rmtree(fallida, ignore_errors=True)
    if app.exists():
        app.rename(anterior)
    shutil.move(str(carpeta_nueva), str(app))
    servicio.reiniciar()
    corriendo = servicio.version_corriendo()
    if corriendo == version:
        return True, f"instalada y corriendo la {version}"
    # Volver atrás
    app.rename(fallida)
    if anterior.exists():
        anterior.rename(app)
    servicio.reiniciar()
    vuelta = servicio.version_corriendo()
    return False, (f"la {version} no contestó (contestó {corriendo!r}); volví a la anterior "
                   f"({vuelta or 'TAMPOCO CONTESTA'}). La fallida quedó en {fallida}")


def correr(env, datos, origen, servicio, firmantes, forzar=False, quieto_min=None,
           exigir_protegido=True):
    """Una pasada. Devuelve un código: 'nada', 'esperando', 'instalada', 'rechazada', 'fallida'."""
    app = datos / "app"
    marca = datos / "actualizador.json"
    previo = json.loads(marca.read_text(encoding="utf-8")) if marca.is_file() else {}
    pub = origen.ultima()
    if not pub:
        return "nada"
    instalada = version_en(app)
    try:
        firmante = verificar_firma(pub["manifiesto"], pub["firma"], firmantes, exigir_protegido)
        m = revisar_publicacion(pub["manifiesto"], pub["paquete"], instalada, previo.get("publicado"))
    except Rechazo as e:
        clave = hashlib.sha256(pub["manifiesto"] + pub["firma"]).hexdigest()
        if previo.get("rechazada") != clave:  # se avisa una vez por publicación, no cada 15 minutos
            registrar(f"RECHAZADA: {e}")
            origen.informar(version_id=pub["id"], version=None, anterior=instalada,
                            resultado="rechazada", detalle=str(e), firmante=None)
            previo["rechazada"] = clave
            marca.write_text(json.dumps(previo), encoding="utf-8")
        return "rechazada"
    if not m:
        return "nada"

    if not forzar:
        quieto = minutos_quieto(servicio.puerto) if quieto_min is None else quieto_min
        minimo = float(env.get("DEPOSITO_ACTUALIZAR_QUIETO_MIN", "10"))
        if quieto is not None and quieto < minimo:
            registrar(f"la {m['version']} espera: hubo movimiento hace {quieto:.0f} min")
            return "esperando"

    with tempfile.TemporaryDirectory(dir=datos) as tmp:
        try:
            nueva = extraer(pub["paquete"], tmp)
            adentro = version_en(nueva)
            if adentro != m["version"]:
                raise Rechazo(f"el manifiesto dice {m['version']} y el paquete trae {adentro}")
        except Rechazo as e:
            registrar(f"RECHAZADA: {e}")
            origen.informar(version_id=pub["id"], version=m["version"], anterior=instalada,
                            resultado="rechazada", detalle=str(e), firmante=firmante)
            return "rechazada"
        registrar(f"instalo la {m['version']} (había {instalada}), firmada por {firmante}")
        ok, detalle = instalar(nueva, app, m["version"], servicio)
    registrar(("OK: " if ok else "FALLÓ: ") + detalle)
    origen.informar(version_id=pub["id"], version=m["version"], anterior=instalada,
                    resultado="instalada" if ok else "fallida", detalle=detalle, firmante=firmante)
    # La publicación se marca como aplicada aunque haya fallado: si no, la reintentaría
    # cada 15 minutos. El arreglo es publicar otra.
    marca.write_text(json.dumps({"publicado": m["publicado"], "version": m["version"],
                                 "resultado": "instalada" if ok else "fallida", "en": ahora()}),
                     encoding="utf-8")
    return "instalada" if ok else "fallida"


# ------------------------------------------------------------------ autoprueba

def autoprueba():
    """Firma y verifica de verdad con ssh-keygen, sobre carpetas temporales. Lo
    único de mentira es el servicio (no reinicia nada)."""
    if not shutil.which("ssh-keygen"):
        raise SystemExit("La autoprueba necesita ssh-keygen")
    fallas = []

    def caso(nombre, obtenido, esperado):
        ok = obtenido == esperado
        print(f"  {'✔' if ok else '✘'} {nombre}: {obtenido}" + ("" if ok else f" (esperaba {esperado})"))
        if not ok:
            fallas.append(nombre)

    class ServicioFalso:
        puerto = 0

        def __init__(self, app, responde=True):
            self.app, self.responde = app, responde

        def reiniciar(self):
            pass

        def version_corriendo(self, esperar=0):
            if not self.responde:
                return None
            return version_en(self.app)

    with tempfile.TemporaryDirectory() as base:
        base = Path(base)
        clave, intrusa = base / "firma", base / "intrusa"
        for k in (clave, intrusa):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", k.name, "-f", str(k)],
                           check=True, capture_output=True)
        firmantes = base / "firmantes"
        publica = (base / "firma.pub").read_text().split()
        firmantes.write_text(f'firmante@deposito namespaces="{NAMESPACE}" {publica[0]} {publica[1]}\n')

        def paquete(version, actualizador_roto=False):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                archivos = {
                    "deposito.py": f'VERSION = "{version}"\n',
                    "actualizador.py": ("raise SystemExit(1)\n" if actualizador_roto
                                        else "import sys; print('1'); sys.exit(0)\n"),
                }
                for nombre, texto in archivos.items():
                    datos = texto.encode()
                    info = tarfile.TarInfo(f"{CARPETA_PAQUETE}/{nombre}")
                    info.size, info.mode = len(datos), 0o755
                    tar.addfile(info, io.BytesIO(datos))
            return buf.getvalue()

        def publicar(carpeta, version, con=clave, publicado=None, permite_bajar=False, **kw):
            carpeta.mkdir(exist_ok=True)
            tar = kw.get("tar") or paquete(version, kw.get("actualizador_roto", False))
            nombre = f"deposito-linux-{version}.tar.gz"
            (carpeta / nombre).write_bytes(tar)
            m = {"app": APP_ID, "version": kw.get("version_manifiesto", version),
                 "sha256": hashlib.sha256(tar).hexdigest(), "paquete": nombre,
                 "publicado": publicado or ahora(), "permite_bajar": permite_bajar}
            texto = json.dumps(m, ensure_ascii=False, indent=2).encode()
            (carpeta / "manifiesto.json").write_bytes(texto)
            sig = carpeta / "manifiesto.json.sig"
            sig.unlink(missing_ok=True)
            subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(con), "-n", NAMESPACE,
                            str(carpeta / "manifiesto.json")], check=True, capture_output=True)
            if kw.get("cambiar_despues"):
                (carpeta / "manifiesto.json").write_bytes(texto.replace(b'"app"', b'"app" ', 1))

        def escenario():
            datos = Path(tempfile.mkdtemp(dir=base))
            (datos / "app").mkdir()
            (datos / "app" / "deposito.py").write_text('VERSION = "1.1"\n')
            return datos

        def pasada(datos, origen, responde=True, quieto=60, forzar=False):
            return correr({}, datos, OrigenCarpeta(origen), ServicioFalso(datos / "app", responde),
                          firmantes, forzar=forzar, quieto_min=quieto, exigir_protegido=False)

        print("Actualizador — autoprueba")
        d = escenario(); o = base / "o1"
        publicar(o, "1.2")
        caso("versión nueva firmada → se instala", pasada(d, o), "instalada")
        caso("  queda corriendo la 1.2", version_en(d / "app"), "1.2")
        caso("  la 1.1 queda como anterior", version_en(d / "app.anterior"), "1.1")
        caso("la misma publicación otra vez → nada", pasada(d, o), "nada")

        d = escenario(); o = base / "o2"
        publicar(o, "1.2", con=intrusa)
        caso("firmada por otra clave → rechazada", pasada(d, o), "rechazada")
        caso("  sigue la 1.1", version_en(d / "app"), "1.1")

        d = escenario(); o = base / "o3"
        publicar(o, "1.2", cambiar_despues=True)
        caso("manifiesto cambiado después de firmar → rechazada", pasada(d, o), "rechazada")

        d = escenario(); o = base / "o4"
        publicar(o, "1.2")
        (o / "deposito-linux-1.2.tar.gz").write_bytes(paquete("6.6"))
        caso("paquete cambiado después de firmar → rechazada", pasada(d, o), "rechazada")

        d = escenario(); o = base / "o5"
        publicar(o, "1.2", version_manifiesto="1.3")
        caso("el manifiesto dice una versión y el paquete trae otra → rechazada", pasada(d, o), "rechazada")

        d = escenario(); o = base / "o6"
        publicar(o, "1.0")
        caso("versión más vieja sin permite_bajar → rechazada", pasada(d, o), "rechazada")
        publicar(o, "1.0", permite_bajar=True)
        caso("versión más vieja con permite_bajar firmado → se instala", pasada(d, o), "instalada")

        d = escenario(); o = base / "o7"
        publicar(o, "1.2", publicado="2026-10-06T10:00:00-03:00")
        pasada(d, o)
        publicar(o, "1.1", publicado="2026-10-06T11:00:00-03:00", permite_bajar=True)
        pasada(d, o)
        publicar(o, "1.2", publicado="2026-10-06T10:00:00-03:00")
        caso("una publicación vieja vuelta a poner → nada", pasada(d, o), "nada")
        caso("  sigue la 1.1", version_en(d / "app"), "1.1")

        d = escenario(); o = base / "o8"
        publicar(o, "1.2")
        caso("hubo movimiento hace 3 min → espera", pasada(d, o, quieto=3), "esperando")
        caso("  con --forzar → se instala", pasada(d, o, quieto=3, forzar=True), "instalada")

        d = escenario(); o = base / "o9"
        publicar(o, "1.2")
        caso("la nueva no contesta → fallida", pasada(d, o, responde=False), "fallida")
        caso("  volvió a la 1.1", version_en(d / "app"), "1.1")

        d = escenario(); o = base / "o10"
        publicar(o, "1.2", actualizador_roto=True)
        caso("el actualizador nuevo no arranca → fallida sin tocar nada", pasada(d, o), "fallida")
        caso("  sigue la 1.1", version_en(d / "app"), "1.1")

        d = escenario(); o = base / "o11"
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("../afuera.py")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        publicar(o, "1.2", tar=buf.getvalue())
        caso("paquete firmado con una ruta que sale de la carpeta → rechazada", pasada(d, o), "rechazada")
        caso("  no escribió afuera", (base / "afuera.py").exists(), False)

        d = escenario(); o = base / "o12"
        publicar(o, "1.2")
        firmantes_bak = firmantes.read_text()
        firmantes.unlink()
        caso("sin lista de firmantes → rechazada", pasada(d, o), "rechazada")
        firmantes.write_text(firmantes_bak)

    print("Todo bien." if not fallas else f"{len(fallas)} falla(s).")
    return 1 if fallas else 0


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description="Actualizador del programa del depósito")
    ap.add_argument("--estado", action="store_true", help="mostrar instalada y publicada, sin instalar")
    ap.add_argument("--forzar", action="store_true", help="no esperar a que el depósito esté quieto")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--autoprueba", action="store_true")
    args = ap.parse_args()

    if args.version:
        print(VERSION_ACTUALIZADOR)
        return 0
    if args.autoprueba:
        return autoprueba()

    global _LOG
    datos, config = carpetas()
    datos.mkdir(parents=True, exist_ok=True)
    _LOG = datos / "actualizaciones.log"
    env = cargar_env(config / ".env")
    origen = origen_de(env)
    if not origen:
        if args.estado:
            print("Sin origen (DEPOSITO_ACTUALIZAR_ORIGEN vacío): el actualizador está apagado.")
        return 0
    servicio = Servicio(int(env.get("DEPOSITO_PUERTO", "8765")))

    if args.estado:
        pub = origen.ultima()
        print(f"Instalada: {version_en(datos / 'app')}")
        if not pub:
            print("Publicada: nada")
            return 0
        m = json.loads(pub["manifiesto"])
        print(f"Publicada: {m.get('version')} ({m.get('publicado')})")
        try:
            print(f"Firma: {verificar_firma(pub['manifiesto'], pub['firma'], FIRMANTES)}")
        except Rechazo as e:
            print(f"Firma: NO SIRVE — {e}")
        return 0

    bloqueo = datos / "actualizador.lock"
    try:
        fd = os.open(bloqueo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        if time.time() - bloqueo.stat().st_mtime < 3600:
            return 0  # otra pasada en curso
        bloqueo.unlink()
        fd = os.open(bloqueo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        resultado = correr(env, datos, origen, servicio, FIRMANTES, forzar=args.forzar)
    finally:
        os.close(fd)
        bloqueo.unlink(missing_ok=True)
    return 1 if resultado in ("rechazada", "fallida") else 0


if __name__ == "__main__":
    sys.exit(main())
