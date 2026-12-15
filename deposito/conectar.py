"""
Conectar una PC de la oficina sin pasarle el link a mano.

En la PC de la oficina se abre «Conectar Oficina» (windows/conectar-oficina.cmd,
doble clic). Ese archivo no lleva ninguna clave: busca solo la PC del depósito en
la red y le pide entrar. En la pantalla del depósito aparece un aviso con el
nombre de la PC, su IP y un código de 4 números, que es el mismo que se ve en la
PC de la oficina. Si alguien toca «Permitir», el archivo recibe la clave del
link, crea el ícono «Oficina» y lo abre. La clave no se tipea ni viaja por
WhatsApp.

Las reglas:
- Pedir entrar no necesita la clave, pero sí estar en la red local (IP privada),
  llamar a esta PC por su IP o por su nombre, y mandar el encabezado de la app.
  Hay como mucho 3 pedidos esperando, uno por PC, y cada uno vence a los 5 minutos.
- Se aprueba solo desde la pantalla del depósito, sentado frente a esa PC.
- La clave se entrega una sola vez, y solo a la misma IP que pidió entrar.
"""

import ipaddress
import secrets
import threading
import time

VENCE_SEG = 300
MAX_ESPERANDO = 3

# La red de la empresa: las privadas, las de CGNAT o VPN (100.64/10) y esta misma PC.
REDES_LOCALES = tuple(ipaddress.ip_network(r) for r in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "100.64.0.0/10", "127.0.0.0/8", "::1/128", "fe80::/10", "fc00::/7"))


class ErrorConexion(Exception):
    """El pedido para conectar no se puede hacer o ya no existe."""


def _ip(texto):
    texto = (texto or "").strip()
    if texto.startswith("::ffff:"):
        texto = texto[len("::ffff:"):]
    try:
        return ipaddress.ip_address(texto)
    except ValueError:
        return None


def es_red_local(ip):
    """¿La IP es de la red local (o de esta misma PC)?"""
    direccion = _ip(ip)
    return bool(direccion) and any(direccion in red for red in REDES_LOCALES)


def host_confiable(host, nombres_propios):
    """¿El pedido llama a esta PC por su IP o por su nombre?

    Frena el «DNS rebinding»: una página de internet que apunta un nombre suyo a
    la IP de esta PC puede hablarle desde el navegador de alguien de la red, con
    los encabezados que quiera. Lo que no puede es usar la IP ni el nombre de la
    PC como nombre del sitio."""
    host = (host or "").strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host
    elif host.count(":") == 1:
        host = host.split(":")[0]
    host = host.rstrip(".")
    if not host:
        return False
    if _ip(host):
        return True
    propios = {"localhost"}
    for nombre in nombres_propios:
        nombre = (nombre or "").strip().lower().rstrip(".")
        if nombre:
            corto = nombre.split(".")[0]
            propios |= {nombre, corto, corto + ".local"}
    return host in propios


def _limpio(texto, largo):
    return " ".join(str(texto or "").split())[:largo]


class Conexiones:
    """Los pedidos para entrar desde otra PC. Viven en memoria: duran 5 minutos.

    Cada pedido tiene dos identificadores: `id`, secreto, que solo conoce la PC
    que pidió (con él consulta y recibe la clave), y `ref`, que es lo que ve y
    contesta la pantalla del depósito."""

    def __init__(self, reloj=time.monotonic):
        self._reloj = reloj
        self._lock = threading.Lock()
        self._pedidos = {}

    def _vencer(self):
        ahora = self._reloj()
        for pid, s in list(self._pedidos.items()):
            if ahora > s["vence"] and s["estado"] in ("esperando", "aprobada"):
                s["estado"] = "vencida"
            if ahora > s["vence"] + VENCE_SEG:  # un rato más, para poder contestar «venció»
                del self._pedidos[pid]

    def pedir(self, ip, pc, usuario):
        """Una PC de la red pide entrar. Devuelve el id (secreto, para consultar) y el código."""
        with self._lock:
            self._vencer()
            # Uno por PC: si la misma IP vuelve a pedir, el pedido anterior se reemplaza.
            for pid, s in list(self._pedidos.items()):
                if s["ip"] == ip and s["estado"] in ("esperando", "aprobada"):
                    del self._pedidos[pid]
            if sum(s["estado"] == "esperando" for s in self._pedidos.values()) >= MAX_ESPERANDO:
                raise ErrorConexion("Ya hay varias PCs esperando permiso: probá de nuevo en unos minutos.")
            nuevo = {
                "id": secrets.token_urlsafe(16), "ref": secrets.token_hex(4),
                "codigo": f"{secrets.randbelow(10000):04d}",
                "ip": ip, "pc": _limpio(pc, 40) or "PC sin nombre", "usuario": _limpio(usuario, 40),
                "estado": "esperando", "vence": self._reloj() + VENCE_SEG, "por": "",
            }
            self._pedidos[nuevo["id"]] = nuevo
            return {"id": nuevo["id"], "codigo": nuevo["codigo"], "vence_seg": VENCE_SEG}

    def consultar(self, pedido_id, ip, clave):
        """La PC que pidió pregunta cómo va. La clave sale una sola vez, y solo a esa IP."""
        with self._lock:
            self._vencer()
            s = self._pedidos.get(pedido_id or "")
            if not s or s["ip"] != ip:
                raise ErrorConexion("Ese pedido no existe o ya venció: volvé a abrir el conector.")
            respuesta = {"estado": s["estado"], "codigo": s["codigo"]}
            if s["estado"] == "aprobada":
                respuesta.update(clave=clave, por=s["por"])
                s["estado"] = "entregada"
            return respuesta

    def responder(self, ref, permitir, por):
        """Desde la pantalla del depósito: se permite o no. Devuelve una copia del pedido."""
        with self._lock:
            self._vencer()
            s = next((s for s in self._pedidos.values() if ref and s["ref"] == ref), None)
            if not s or s["estado"] != "esperando":
                raise ErrorConexion("Ese pedido ya no está esperando: venció o ya se contestó.")
            s["estado"] = "aprobada" if permitir else "rechazada"
            s["por"] = _limpio(por, 60)
            return {k: v for k, v in s.items() if k != "id"}

    def esperando(self):
        """Lo que se muestra en la pantalla del depósito (sin el id, que es secreto)."""
        with self._lock:
            self._vencer()
            ahora = self._reloj()
            return [{"ref": s["ref"], "pc": s["pc"], "usuario": s["usuario"], "ip": s["ip"],
                     "codigo": s["codigo"], "quedan_seg": max(0, int(s["vence"] - ahora))}
                    for s in sorted(self._pedidos.values(), key=lambda s: s["vence"])
                    if s["estado"] == "esperando"]
