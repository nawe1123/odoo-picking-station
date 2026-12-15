#!/usr/bin/env bash
# Instalador del programa del depósito — para Linux Mint.
#
#   bash instalar.sh                 instala, o actualiza conservando la configuración
#   bash instalar.sh --reconfigurar  vuelve a preguntar la clave de Odoo, los operarios y la impresora
#   bash instalar.sh --sin-probar    no prueba la conexión con Odoo (por si no hay internet al instalar)
#
# Se corre con el usuario de la PC del depósito, NO como root. Usa sudo solo si
# falta la librería de los PDF (apt) o para abrir el puerto en el firewall, y
# avisa antes. La clave de Odoo queda en ~/.config/deposito/.env, que solo
# puede leer este usuario: nunca en el programa ni en la pantalla.
#
# Desde la 1.0 pregunta si lo que se marca en el programa se guarda en Odoo
# (DEPOSITO_ESCRIBIR_ODOO). Al actualizar una instalación vieja, que no tenía esa
# opción, la pregunta una vez y la agrega al .env sin tocar lo demás.
#
# Desde la 1.1 deja andando el actualizador (actualizador.py): cada 15 minutos
# busca en la base una versión nueva y la instala sola, pero solo si la firmó
# el responsable. La clave pública del firmante va a /etc/deposito/ con sudo, para que
# nada que corra con este usuario pueda agregarse como firmante.

set -euo pipefail

NOMBRE="deposito"
PAQUETE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATOS="${XDG_DATA_HOME:-$HOME/.local/share}/$NOMBRE"
APP="$DATOS/app"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/$NOMBRE"
ENV_FILE="$CONFIG/.env"
MENU="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOARRANQUE="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
UNIDADES="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SERVICIO="deposito.service"
ACTUALIZADOR="deposito-actualizar"
FIRMANTES_ETC="/etc/deposito/firmantes_autorizados"
PG_HOST_DEF="${DEPOSITO_PG_HOST:-}"
PUERTO=8765
ODOO_URL_DEF=""
ODOO_DB_DEF=""

RECONFIGURAR=0
PROBAR=1
for arg in "$@"; do
  case "$arg" in
    --reconfigurar) RECONFIGURAR=1 ;;
    --sin-probar) PROBAR=0 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg (usá --help)" >&2; exit 2 ;;
  esac
done

paso()   { printf '\n\033[1;34m▸ %s\033[0m\n' "$*"; }
ok()     { printf '  \033[32m✔\033[0m %s\n' "$*"; }
aviso()  { printf '  \033[33m!\033[0m %s\n' "$*"; }
error()  { printf '\n  \033[31m✘ %s\033[0m\n\n' "$*" >&2; exit 1; }

# preguntar "texto" [defecto]  ->  deja la respuesta en RESPUESTA
preguntar() {
  local r=""
  read -r -p "  $1 " r || true
  RESPUESTA="${r:-${2:-}}"
}

# si "pregunta" [s|n]  ->  0 si contesta que sí
si() {
  local def="${2:-s}" r="" opciones="s/N"
  [ "$def" = "s" ] && opciones="S/n"
  read -r -p "  $1 [$opciones] " r || true
  case "${r:-$def}" in [sSyY]*) return 0 ;; *) return 1 ;; esac
}

# Deja en ESCRIBIR 1 o 0: si lo que se marca en el programa se guarda en Odoo.
preguntar_escritura() {
  echo "  El programa puede guardar en Odoo lo que se marca (mandado al depósito, preparado):"
  echo "  el campo «Depósito» de la orden de entrega, la estrella si es urgente y una nota interna"
  echo "  con quién lo hizo. Nunca valida entregas ni toca stock: eso sigue siendo de la oficina."
  ESCRIBIR=0
  if si "¿Guardar en Odoo lo que se marca en el programa?" s; then ESCRIBIR=1; fi
}

# Escribe un acceso directo (.desktop) que abre la pantalla del depósito.
escribir_lanzador() {
  cat > "$1" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Depósito
GenericName=Pedidos para preparar
Comment=Los pedidos que manda la oficina, con la hoja para imprimir
Exec="$PY" "$APP/deposito.py" --modo deposito
Icon=$APP/web/icono.svg
Terminal=false
Categories=Office;
StartupNotify=false
EOF
}

printf '\n\033[1mPrograma del depósito\033[0m\n'
echo "  Instalación para Linux Mint. Tarda un par de minutos."

[ "$(id -u)" -ne 0 ] || error "No lo corras como root ni con sudo: corrélo con el usuario del depósito (bash instalar.sh)."
[ -f "$PAQUETE/deposito.py" ] || error "No encuentro deposito.py al lado de la carpeta linux/: descomprimí el paquete entero."

# --------------------------------------------------------------------------
paso "1/8 · El sistema"
SISTEMA="$( (. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-Linux}") || echo Linux)"
FAMILIA="$( (. /etc/os-release 2>/dev/null && echo " ${ID:-} ${ID_LIKE:-} ") || true)"
ok "$SISTEMA"
case "$FAMILIA" in
  *" linuxmint "*|*" ubuntu "*|*" debian "*) ;;
  *) aviso "No parece Linux Mint ni Ubuntu: sigo igual, pero algún paso puede fallar." ;;
esac

# --------------------------------------------------------------------------
paso "2/8 · Python y la librería de los PDF"
PY="$(command -v python3 || true)"
[ -n "$PY" ] || error "Falta python3. Instalalo con: sudo apt install python3"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
  || error "Hace falta Python 3.8 o más nuevo."
ok "Python $("$PY" -c 'import platform; print(platform.python_version())')"

if "$PY" -c 'import reportlab' 2>/dev/null; then
  ok "reportlab $("$PY" -c 'import reportlab; print(reportlab.Version)')"
else
  aviso "Falta reportlab, la librería que arma los PDF. La instalo con apt: te pide la contraseña de este usuario."
  if sudo apt-get install -y python3-reportlab \
     || { sudo apt-get update && sudo apt-get install -y python3-reportlab; }; then
    ok "reportlab instalado con apt"
  elif "$PY" -m pip install --user reportlab \
       || "$PY" -m pip install --user --break-system-packages reportlab; then
    ok "reportlab instalado con pip, solo para este usuario"
  else
    error "No pude instalar reportlab. Probá a mano: sudo apt install python3-reportlab"
  fi
  "$PY" -c 'import reportlab' 2>/dev/null || error "reportlab se instaló pero Python no lo encuentra."
fi

if command -v lp >/dev/null 2>&1; then
  ok "Impresión: CUPS instalado"
else
  aviso "Falta el comando lp (CUPS): no va a imprimir directo. Se arregla con: sudo apt install cups-client"
fi

# --------------------------------------------------------------------------
paso "3/8 · Copio el programa"
if [ -f "$APP/deposito.py" ]; then
  "$PY" "$APP/deposito.py" --detener >/dev/null 2>&1 || true   # la versión vieja, si estaba abierta
fi
mkdir -p "$DATOS"
NUEVO="$(mktemp -d "$DATOS/app.nuevo.XXXXXX")"
cp -R "$PAQUETE/." "$NUEVO/"
find "$NUEVO" -name '__pycache__' -type d -prune -exec rm -rf {} +
if [ -d "$APP" ]; then
  rm -rf "$APP.viejo"
  mv "$APP" "$APP.viejo"
fi
mv "$NUEVO" "$APP"
rm -rf "$APP.viejo"
chmod 755 "$APP/deposito.py"
chmod 755 "$APP"/linux/*.sh 2>/dev/null || true
ok "En $APP"

# --------------------------------------------------------------------------
paso "4/8 · Configuración"
if [ -f "$ENV_FILE" ] && [ "$RECONFIGURAR" -eq 0 ]; then
  ok "Uso la que ya estaba ($ENV_FILE). Para cambiarla: bash instalar.sh --reconfigurar"
  # Una instalación de antes de la 1.0 no tiene la opción de escribir en Odoo: se pregunta una vez.
  if ! grep -q '^DEPOSITO_ESCRIBIR_ODOO=' "$ENV_FILE"; then
    preguntar_escritura
    {
      echo "# Guardar en Odoo lo que se marca (el campo «Depósito» y una nota en la orden de entrega)."
      echo "DEPOSITO_ESCRIBIR_ODOO=$ESCRIBIR"
    } >> "$ENV_FILE"
    ok "Guardado en la configuración: DEPOSITO_ESCRIBIR_ODOO=$ESCRIBIR"
  fi
else
  mkdir -p "$CONFIG"
  chmod 700 "$CONFIG"
  while [ -z "$ODOO_URL_DEF" ]; do
    preguntar "Dirección de Odoo (por ejemplo https://miempresa.odoo.com):" ""
    ODOO_URL_DEF="$(printf '%s' "$RESPUESTA" | tr -d '[:space:]')"
  done
  while [ -z "$ODOO_DB_DEF" ]; do
    preguntar "Nombre de la base de Odoo (en odoo.com, lo que va antes de .odoo.com):" ""
    ODOO_DB_DEF="$(printf '%s' "$RESPUESTA" | tr -d '[:space:]')"
  done
  echo "  El programa lee Odoo con una clave de API. Se genera en Odoo: tu foto (arriba a la derecha)"
  echo "  › Mi perfil › Seguridad de la cuenta › Nueva clave de API. Ponele de nombre «PC Depósito»,"
  echo "  así se puede revocar sola sin tocar las demás."
  CLAVE_API=""
  for intento in 1 2 3; do
    if ! read -r -s -p "  Pegá la clave de API (no se ve mientras la pegás) y apretá Enter: " CLAVE_API; then
      echo
      error "No llegó ninguna clave."
    fi
    echo
    CLAVE_API="$(printf '%s' "$CLAVE_API" | tr -d '[:space:]')"
    [ -n "$CLAVE_API" ] && break
    aviso "Quedó vacía, probá de nuevo."
  done
  [ -n "$CLAVE_API" ] || error "Sin clave de API el programa no puede leer Odoo."

  echo "  Las personas se cargan ahora, pero después se agregan y se sacan desde el programa"
  echo "  («Ajustes: personas e impresora»), sin volver a instalar."
  preguntar "Nombres de los operarios del depósito, separados por coma (Enter = ninguno por ahora):" ""
  OPERARIOS="$(printf '%s' "$RESPUESTA" | tr -d "\"'\\\\\r\n")"
  preguntar "¿Quién manda los pedidos desde la oficina? (Enter = ninguno por ahora):" ""
  OFICINA="$(printf '%s' "$RESPUESTA" | tr -d "\"'\\\\\r\n")"

  IMPRESORA=""
  if command -v lpstat >/dev/null 2>&1; then
    # lpstat -e lista las impresoras (CUPS 2.2 en adelante); si no está, se sacan de lpstat -a.
    mapfile -t LISTA < <(LC_ALL=C lpstat -e 2>/dev/null \
                         || LC_ALL=C lpstat -a 2>/dev/null | awk '{print $1}' || true)
    PRED="$(LC_ALL=C lpstat -d 2>/dev/null | sed -n 's/^system default destination: //p' || true)"
    if [ "${#LISTA[@]}" -eq 0 ]; then
      aviso "No hay impresoras instaladas en esta PC. La hoja se va a poder ver en pantalla; cuando"
      aviso "instalen la impresora del depósito y quede como predeterminada, el programa la usa sola."
    else
      echo "  Impresoras de esta PC:"
      for i in "${!LISTA[@]}"; do
        marca=""
        if [ "${LISTA[$i]}" = "$PRED" ]; then marca="   (la predeterminada)"; fi
        echo "    $((i + 1))) ${LISTA[$i]}$marca"
      done
      preguntar "¿En cuál salen las hojas? Número, o Enter para la predeterminada:" ""
      if [[ "$RESPUESTA" =~ ^[0-9]+$ ]] && [ "$RESPUESTA" -ge 1 ] && [ "$RESPUESTA" -le "${#LISTA[@]}" ]; then
        IMPRESORA="${LISTA[$((RESPUESTA - 1))]}"
      fi
    fi
  fi

  KIOSCO=0
  if si "¿La pantalla del depósito ocupa toda la pantalla, sin barras del navegador (modo kiosco)?" n; then
    KIOSCO=1
  fi

  preguntar_escritura

  # La clave del link de la oficina se conserva si ya existía: si no, el ícono de la oficina dejaría de andar.
  CLAVE_OFICINA=""
  if [ -f "$ENV_FILE" ]; then
    CLAVE_OFICINA="$(sed -n 's/^DEPOSITO_CLAVE=//p' "$ENV_FILE" | tail -n 1)"
  fi
  if [ "${#CLAVE_OFICINA}" -lt 12 ]; then
    CLAVE_OFICINA="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(12))')"
  fi

  (
    umask 077
    cat > "$ENV_FILE" <<EOF
# Programa del depósito. Lo escribió linux/instalar.sh el $(date '+%Y-%m-%d %H:%M').
# Tiene la clave de Odoo: no se copia, no se manda por WhatsApp, no va a ningún repo.
ODOO_URL=$ODOO_URL_DEF
ODOO_DB=$ODOO_DB_DEF
ODOO_API_KEY=$CLAVE_API
DEPOSITO_PUERTO=$PUERTO
# Esta PC es el centro: escucha en la red y la oficina entra con la clave del link.
DEPOSITO_ESCUCHAR=0.0.0.0
DEPOSITO_CLAVE=$CLAVE_OFICINA
# Desde esta PC solo se abre la pantalla del depósito.
DEPOSITO_PANTALLAS_LOCALES=deposito
# Las primeras personas de cada lado: después se manejan desde «Ajustes», en el programa.
DEPOSITO_OPERARIOS=$OPERARIOS
DEPOSITO_OFICINA=$OFICINA
DEPOSITO_IMPRESORA=$IMPRESORA
DEPOSITO_KIOSCO=$KIOSCO
# Guardar en Odoo lo que se marca (el campo «Depósito» y una nota en la orden de entrega).
DEPOSITO_ESCRIBIR_ODOO=$ESCRIBIR
EOF
  )
  chmod 600 "$ENV_FILE"
  unset CLAVE_API
  ok "Guardada en $ENV_FILE (solo la lee este usuario)"
fi

# --------------------------------------------------------------------------
paso "5/8 · Pruebo la conexión con Odoo"
if [ "$PROBAR" -eq 1 ]; then
  if SALIDA="$("$PY" "$APP/deposito.py" --probar 2>&1)"; then
    ok "$SALIDA"
  else
    printf '%s\n' "$SALIDA" | sed 's/^/    /'
    error "No pude leer Odoo. Revisá la clave y que haya internet, y corré: bash instalar.sh --reconfigurar"
  fi
else
  aviso "Salteado (--sin-probar)."
fi

# --------------------------------------------------------------------------
paso "6/8 · Ícono, menú y arranque"
mkdir -p "$MENU"
escribir_lanzador "$MENU/$NOMBRE.desktop"
update-desktop-database "$MENU" >/dev/null 2>&1 || true
ok "En el menú: Oficina › Depósito"

ESCRITORIO="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
if [ -z "$ESCRITORIO" ] || [ "$ESCRITORIO" = "$HOME" ]; then
  ESCRITORIO="$HOME/Escritorio"
fi
if [ -d "$ESCRITORIO" ]; then
  escribir_lanzador "$ESCRITORIO/$NOMBRE.desktop"
  chmod +x "$ESCRITORIO/$NOMBRE.desktop"
  # Sin esto, el escritorio de Mint pregunta si se confía en el ícono la primera vez.
  gio set "$ESCRITORIO/$NOMBRE.desktop" metadata::trusted true >/dev/null 2>&1 || true
  ok "Ícono en el escritorio"
else
  aviso "No encontré la carpeta del escritorio: queda solo en el menú."
fi

mkdir -p "$UNIDADES"
cat > "$UNIDADES/$SERVICIO" <<EOF
[Unit]
Description=Programa del depósito

[Service]
Type=simple
ExecStart="$PY" "$APP/deposito.py" --sin-ventana
WorkingDirectory=$APP
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
if command -v systemctl >/dev/null 2>&1 \
   && systemctl --user daemon-reload >/dev/null 2>&1 \
   && systemctl --user enable "$SERVICIO" >/dev/null 2>&1 \
   && systemctl --user restart "$SERVICIO" >/dev/null 2>&1; then
  ok "Corre solo como servicio: arranca con la sesión y, si se cae, se levanta"
else
  rm -f "$UNIDADES/$SERVICIO"
  aviso "No lo pude dejar como servicio: arranca cuando se abre el ícono."
fi

mkdir -p "$AUTOARRANQUE"
if si "¿Que la pantalla del depósito se abra sola al prender la PC?" s; then
  escribir_lanzador "$AUTOARRANQUE/$NOMBRE.desktop"
  echo "X-GNOME-Autostart-Delay=8" >> "$AUTOARRANQUE/$NOMBRE.desktop"
  ok "Se abre sola al iniciar la sesión"
else
  rm -f "$AUTOARRANQUE/$NOMBRE.desktop"
  ok "No se abre sola: se abre con el ícono"
fi

# --------------------------------------------------------------------------
paso "7/8 · La red, para que entre la PC de la oficina"
abrir_puerto() {
  local red
  for red in 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12; do
    sudo ufw allow from "$red" to any port "$PUERTO" proto tcp comment 'deposito' >/dev/null || return 1
  done
}
if [ -r /etc/ufw/ufw.conf ] && grep -qi '^ENABLED=yes' /etc/ufw/ufw.conf; then
  aviso "El firewall de esta PC está prendido: así, la PC de la oficina no puede entrar."
  if si "¿Abro el puerto $PUERTO solo para la red local? (pide la contraseña)" s; then
    if abrir_puerto; then
      ok "Puerto $PUERTO abierto para la red local"
    else
      aviso "No pude. A mano: sudo ufw allow from 192.168.0.0/16 to any port $PUERTO proto tcp"
    fi
  fi
else
  ok "El firewall no bloquea la entrada"
fi

# IP fija: si la del router cambia, el link de la oficina deja de andar.
if command -v nmcli >/dev/null 2>&1 && [ -f "$APP/linux/fijar-ip.sh" ]; then
  ESTADO_IP="$(bash "$APP/linux/fijar-ip.sh" --estado 2>/dev/null || true)"
  case "$ESTADO_IP" in
    fija\ *) ok "La IP de esta PC ya está fija (${ESTADO_IP#fija }): el link de la oficina no cambia" ;;
    automatica\ *)
      aviso "La IP de esta PC (${ESTADO_IP#automatica }) la da el router y puede cambiar: el link de la oficina dejaría de andar."
      if si "¿La dejo fija en ${ESTADO_IP#automatica }? El link de la oficina sigue siendo el mismo." s; then
        bash "$APP/linux/fijar-ip.sh" --si \
          || aviso "No se pudo: se puede reintentar con  bash $APP/linux/fijar-ip.sh"
      fi ;;
    *) aviso "No pude ver si la IP es fija: se revisa con  bash $APP/linux/fijar-ip.sh" ;;
  esac
fi

# --------------------------------------------------------------------------
paso "8/8 · Actualizaciones a distancia (solo las que firma el responsable)"
ACTUALIZA=1
if [ ! -f "$APP/linux/firmantes_autorizados" ]; then
  aviso "El paquete no trae la clave del firmante: sin ella no se instala ninguna actualización."
  ACTUALIZA=0
fi
if [ "$ACTUALIZA" -eq 1 ] && ! cmp -s "$APP/linux/firmantes_autorizados" "$FIRMANTES_ETC" 2>/dev/null; then
  echo "  Copio la clave pública del firmante a $FIRMANTES_ETC (pide la contraseña de este usuario)."
  if sudo install -d -o root -g root -m 755 /etc/deposito \
     && sudo install -o root -g root -m 644 "$APP/linux/firmantes_autorizados" "$FIRMANTES_ETC"; then
    ok "Solo se van a instalar versiones firmadas por: $(grep -v '^#' "$FIRMANTES_ETC" | awk '{print $1}' | paste -sd, -)"
  else
    aviso "No pude copiarla: el actualizador queda apagado."
    ACTUALIZA=0
  fi
fi
if [ "$ACTUALIZA" -eq 1 ]; then
  if ! "$PY" -c 'import psycopg2' 2>/dev/null; then
    sudo apt-get install -y python3-psycopg2 >/dev/null || aviso "No pude instalar python3-psycopg2"
  fi
  if ! command -v ssh-keygen >/dev/null 2>&1; then
    sudo apt-get install -y openssh-client >/dev/null || aviso "No pude instalar openssh-client"
  fi
  if ! grep -q '^DEPOSITO_ACTUALIZAR_ORIGEN=' "$ENV_FILE"; then
    echo "  El actualizador lee las versiones de la base con el usuario deposito_pc de Postgres."
    echo "  La clave la tiene quien administra la base. Enter para dejarlo apagado por ahora."
    CLAVE_PG=""
    read -r -s -p "  Clave de deposito_pc (no se ve): " CLAVE_PG || true
    echo
    CLAVE_PG="$(printf '%s' "$CLAVE_PG" | tr -d '[:space:]')"
    if [ -n "$CLAVE_PG" ] && [ -z "$PG_HOST_DEF" ]; then
      preguntar "¿En qué servidor está esa base de Postgres? (IP o nombre):" ""
      PG_HOST_DEF="$(printf '%s' "$RESPUESTA" | tr -d '[:space:]')"
    fi
    if [ -n "$CLAVE_PG" ] && [ -n "$PG_HOST_DEF" ]; then
      {
        echo "# Actualizaciones a distancia (actualizador.py): solo instala lo que firma el responsable."
        echo "DEPOSITO_ACTUALIZAR_ORIGEN=postgres"
        echo "DEPOSITO_PG_HOST=$PG_HOST_DEF"
        echo "DEPOSITO_PG_DB=${DEPOSITO_PG_DB:-deposito}"
        echo "DEPOSITO_PG_USER=deposito_pc"
        echo "DEPOSITO_PG_PASSWORD=$CLAVE_PG"
      } >> "$ENV_FILE"
      chmod 600 "$ENV_FILE"
      ok "Conexión guardada en $ENV_FILE"
    else
      aviso "Sin clave: el actualizador queda instalado pero apagado. Se prende corriendo de nuevo el instalador."
    fi
    unset CLAVE_PG
  fi
  mkdir -p "$UNIDADES"
  printf '%s\n' "[Unit]" "Description=Actualizador del programa del depósito" "" \
    "[Service]" "Type=oneshot" "ExecStart=\"$PY\" \"$APP/actualizador.py\"" \
    > "$UNIDADES/$ACTUALIZADOR.service"
  printf '%s\n' "[Unit]" "Description=Busca versiones nuevas del programa del depósito cada 15 minutos" "" \
    "[Timer]" "OnBootSec=5min" "OnUnitActiveSec=15min" "RandomizedDelaySec=60" "" \
    "[Install]" "WantedBy=timers.target" \
    > "$UNIDADES/$ACTUALIZADOR.timer"
  if systemctl --user daemon-reload >/dev/null 2>&1 \
     && systemctl --user enable --now "$ACTUALIZADOR.timer" >/dev/null 2>&1; then
    ok "Busca versiones nuevas cada 15 minutos. Estado: python3 $APP/actualizador.py --estado"
  else
    aviso "No pude prender el temporizador del actualizador."
  fi
  # Sin esto, los servicios de este usuario se apagan cuando se cierra la sesión.
  sudo loginctl enable-linger "$(id -un)" >/dev/null 2>&1 || true
fi

# --------------------------------------------------------------------------
printf '\n\033[1;32mListo: el programa del depósito quedó instalado.\033[0m\n\n'
echo "  · Se abre con el ícono «Depósito» (escritorio o menú)."
echo "  · Para conectar la PC de la oficina, en esa PC abrí «Conectar Oficina»"
echo "    (el archivo .cmd que viene al lado de este paquete) con doble clic. Si no lo tenés,"
echo "    en esa PC abrí Edge y escribí una de estas direcciones:"
for IP_LAN in $(hostname -I 2>/dev/null); do
  case "$IP_LAN" in *:*|127.*) ;; *) echo "        $IP_LAN:$PUERTO/conectar" ;; esac
done
echo "    En esta pantalla va a aparecer un aviso con un código: tocá «Permitir»."
echo "    El link con la clave, por si hace falta a mano: python3 $APP/deposito.py --link-oficina"
if [ -f "$APP/linux/fijar-ip.sh" ] && ! bash "$APP/linux/fijar-ip.sh" --estado 2>/dev/null | grep -q '^fija'; then
  echo "    La IP de esta PC no está fija: si cambia, hay que volver a conectar la oficina."
  echo "    Para fijarla: bash $APP/linux/fijar-ip.sh"
fi
echo "  · Registro del programa: $DATOS/deposito.log"
echo "  · Desinstalar: bash $APP/linux/desinstalar.sh"
echo
if si "¿Abro la pantalla del depósito ahora?" s; then
  ("$PY" "$APP/deposito.py" --modo deposito >/dev/null 2>&1 &)
fi
