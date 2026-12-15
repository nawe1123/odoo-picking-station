#!/usr/bin/env bash
# Deja fija la IP de esta PC (la del depósito), para que el link de la oficina no cambie.
#
#   bash fijar-ip.sh                fija la IP que tiene ahora: el link de la oficina sigue igual
#   bash fijar-ip.sh 192.168.1.50   fija otra IP de la misma red (y hay que pasarle el link nuevo)
#   bash fijar-ip.sh --automatica   vuelve a la IP automática del router, como venía
#   bash fijar-ip.sh --estado       solo dice si está fija o automática
#
# Usa NetworkManager (nmcli), el que trae Linux Mint, y pide la contraseña
# (sudo) para cambiar la conexión. Si después del cambio la PC no llega al
# router, vuelve sola a como estaba.
#
# Lo más prolijo, si alguien tiene la clave del router, es además reservar la
# IP ahí («reserva DHCP» o «IP fija por MAC»): este script muestra la MAC.

set -euo pipefail

ok()     { printf '  \033[32m✔\033[0m %s\n' "$*"; }
aviso()  { printf '  \033[33m!\033[0m %s\n' "$*"; }
error()  { printf '\n  \033[31m✘ %s\033[0m\n\n' "$*" >&2; exit 1; }
si() {
  local def="${2:-s}" r="" opciones="s/N"
  [ "$def" = "s" ] && opciones="S/n"
  read -r -p "  $1 [$opciones] " r || true
  case "${r:-$def}" in [sSyY]*) return 0 ;; *) return 1 ;; esac
}

AUTOMATICA=0
CONFIRMADO=0
ESTADO=0
IP_PEDIDA=""
for arg in "$@"; do
  case "$arg" in
    --automatica) AUTOMATICA=1 ;;
    --si) CONFIRMADO=1 ;;
    --estado) ESTADO=1 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    [0-9]*.[0-9]*.[0-9]*.[0-9]*) IP_PEDIDA="$arg" ;;
    *) echo "Opción desconocida: $arg (usá --help)" >&2; exit 2 ;;
  esac
done

command -v nmcli >/dev/null 2>&1 \
  || error "Esta PC no usa NetworkManager (falta nmcli): la IP se fija en el router, con la reserva por MAC."

# La placa por la que sale a la red: la de la ruta por defecto.
PLACA="$(ip -4 route show default 2>/dev/null \
         | awk '{for (i = 1; i < NF; i++) if ($i == "dev") {print $(i + 1); exit}}' || true)"
[ -n "$PLACA" ] || error "No encontré la conexión a la red. ¿Está enchufado el cable o conectado el wifi?"

# nmcli -g devuelve los valores sueltos: varios en una línea separados por « | »,
# y los dos puntos de la MAC escapados con barra.
valor() { nmcli -g "$1" device show "$PLACA" 2>/dev/null | head -n 1 || true; }
CONEXION="$(valor GENERAL.CONNECTION)"
[ -n "$CONEXION" ] || error "La placa $PLACA no tiene una conexión de NetworkManager."
DIRECCION="$(valor IP4.ADDRESS | sed 's/ | .*//')"
IP_ACTUAL="${DIRECCION%/*}"
PREFIJO="${DIRECCION#*/}"
PUERTA="$(valor IP4.GATEWAY)"
DNS="$(valor IP4.DNS | sed 's/ | /,/g')"
MAC="$(valor GENERAL.HWADDR | sed 's/\\:/:/g')"
METODO="$(nmcli -g ipv4.method connection show "$CONEXION" 2>/dev/null | head -n 1 || true)"
[ -n "$IP_ACTUAL" ] && [ -n "$PUERTA" ] || error "La conexión «$CONEXION» no tiene IP o router: no la toco."

if [ "$ESTADO" -eq 1 ]; then
  if [ "$METODO" = "manual" ]; then echo "fija $IP_ACTUAL"; else echo "automatica $IP_ACTUAL"; fi
  exit 0
fi

a_automatica() {
  sudo nmcli connection modify "$CONEXION" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns ""
  sudo nmcli connection up "$CONEXION" >/dev/null
}

echo "  Conexión: «$CONEXION» ($PLACA)"
echo "  IP ahora: $IP_ACTUAL/$PREFIJO · router: $PUERTA · $([ "$METODO" = "manual" ] && echo "ya está fija" || echo "automática")"
echo "  MAC de esta PC (para reservar la IP en el router): ${MAC:-desconocida}"

if [ "$AUTOMATICA" -eq 1 ]; then
  if [ "$METODO" != "manual" ]; then ok "Ya estaba en automática: no hay nada que cambiar."; exit 0; fi
  a_automatica
  ok "Listo: vuelve a tomar la IP automática del router. Ojo: el link de la oficina puede cambiar."
  exit 0
fi

IP="${IP_PEDIDA:-$IP_ACTUAL}"
if [ "$METODO" = "manual" ] && [ "$IP" = "$IP_ACTUAL" ]; then
  ok "La IP ya está fija en $IP: el link de la oficina no cambia."
  exit 0
fi
if [ "$IP" != "$IP_ACTUAL" ]; then
  if [ "$PREFIJO" = "24" ] && [ "${IP%.*}" != "${IP_ACTUAL%.*}" ]; then
    error "$IP no es de esta red (${IP_ACTUAL%.*}.x)."
  fi
  if ping -c 1 -W 1 "$IP" >/dev/null 2>&1; then
    error "La IP $IP ya la usa otro equipo de la red: elegí otra."
  fi
fi

echo "  Va a quedar fija en: $IP/$PREFIJO (router $PUERTA, DNS ${DNS:-$PUERTA})"
if [ "$CONFIRMADO" -ne 1 ] && ! si "¿La dejo fija? Pide la contraseña y la red se corta un par de segundos." s; then
  echo "  No cambié nada."
  exit 0
fi

sudo nmcli connection modify "$CONEXION" ipv4.method manual ipv4.addresses "$IP/$PREFIJO" \
  ipv4.gateway "$PUERTA" ipv4.dns "${DNS:-$PUERTA}"
sudo nmcli connection up "$CONEXION" >/dev/null
# Hasta unos 20 segundos para volver a llegar al router: el wifi tarda más en reconectar.
llego=0
for intento in 1 2 3 4 5; do
  sleep 2
  if ping -c 1 -W 2 "$PUERTA" >/dev/null 2>&1; then llego=1; break; fi
done
if [ "$llego" -eq 1 ]; then
  ok "Listo: esta PC queda siempre en $IP."
  aviso "Si el router le diera esta misma IP a otro equipo mientras esta PC está apagada, chocarían."
  aviso "Para evitarlo del todo, reservá también la IP $IP en el router para la MAC ${MAC:-de esta PC}."
else
  aviso "Con la IP fija no llego al router: vuelvo a la automática."
  a_automatica || true
  error "No se pudo fijar la IP. Probá reservarla en el router, con la MAC ${MAC:-de esta PC}."
fi

APP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$IP" != "$IP_ACTUAL" ] && [ -f "$APP/deposito.py" ]; then
  aviso "La IP cambió: el link de la oficina ahora es otro. Pasale a la oficina el nuevo:"
  python3 "$APP/deposito.py" --link-oficina 2>/dev/null | sed -n 's/^ *\(http.*\)/      \1/p' || true
fi
