"use strict";
// Depósito. Una sola página con dos pantallas: /deposito (operarios) y /oficina.

const MODO = location.pathname.startsWith("/oficina") ? "oficina" : "deposito";
const PESTANAS = {
  deposito: [["para_preparar", "Para preparar"], ["preparados", "Ya preparados"], ["salieron", "Salieron"]],
  oficina: [["para_enviar", "Para enviar"], ["en_deposito", "En el depósito"],
            ["preparados", "Preparados"], ["salieron", "Salieron"]],
};

let estado = null;
let pestana = leer("pestana_" + MODO) || PESTANAS[MODO][0][0];
let vistos = null;           // ids que ya estaban en «para preparar», para avisar de los nuevos
const nuevos = new Set();
let ultimoError = null;
let firmaPintada = "";        // lo último que se dibujó: si no cambió nada, no se redibuja
let pintadoEn = 0;

const $ = (s, raiz = document) => raiz.querySelector(s);

// ---------------------------------------------------------------- utilidades

function leer(k) { try { return localStorage.getItem("dep_" + k); } catch { return null; } }
function guardar(k, v) { try { localStorage.setItem("dep_" + k, v); } catch { /* sin almacenamiento */ } }

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(ruta, datos) {
  const opciones = datos === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Deposito": "1" },
    body: JSON.stringify(datos),
  };
  const r = await fetch(ruta, opciones);
  let cuerpo = null;
  try { cuerpo = await r.json(); } catch { /* sin cuerpo */ }
  if (!r.ok) {
    const error = new Error((cuerpo && cuerpo.error) || "Error " + r.status);
    error.status = r.status;
    throw error;
  }
  return cuerpo;
}

function hora(d) { return d.toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }); }

function hace(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const seg = (Date.now() - d.getTime()) / 1000;
  if (seg < 60) return "recién";
  if (seg < 3600) return "hace " + Math.floor(seg / 60) + " min";
  const hoy = new Date();
  if (d.toDateString() === hoy.toDateString()) return "hoy " + hora(d);
  const ayer = new Date(hoy); ayer.setDate(hoy.getDate() - 1);
  if (d.toDateString() === ayer.toDateString()) return "ayer " + hora(d);
  const dias = Math.floor(seg / 86400);
  const fecha = d.toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit" });
  return dias < 7 ? fecha + " " + hora(d) : fecha + " (hace " + dias + " días)";
}

function diasDesde(iso) { return iso ? (Date.now() - new Date(iso).getTime()) / 86400000 : 0; }

// «a las 14:32»: en las listas agrupadas por día, el día ya está en el título.
function aLas(iso) { return iso ? "a las " + hora(new Date(iso)) : ""; }

// «Hoy · martes 14/10», «Ayer · lunes 13/10», «Viernes 10/10».
function tituloDia(d) {
  const hoy = new Date();
  const ayer = new Date(hoy); ayer.setDate(hoy.getDate() - 1);
  const nombre = d.toLocaleDateString("es-AR", { weekday: "long", day: "2-digit", month: "2-digit" }).replace(",", "").replace(/-/g, "/");
  if (d.toDateString() === hoy.toDateString()) return "Hoy · " + nombre;
  if (d.toDateString() === ayer.toDateString()) return "Ayer · " + nombre;
  return nombre.charAt(0).toUpperCase() + nombre.slice(1);
}

// Una lista ya ordenada (la más nueva primero), cortada por día, con un título por día.
function porDia(lista, fechaDe, fila) {
  let html = "", dia = null;
  for (const p of lista) {
    const iso = fechaDe(p);
    const clave = iso ? new Date(iso).toDateString() : "";
    if (clave !== dia) {
      if (dia !== null) html += "</div>";
      html += '<div class="grupo-titulo">' + esc(iso ? tituloDia(new Date(iso)) : "Sin fecha") + '</div><div class="lista">';
      dia = clave;
    }
    html += fila(p);
  }
  return dia !== null ? html + "</div>" : html;
}

// ------------------------------------------------- el día que sale (desde la 1.3)

const DIAS = ["domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"];
// «2026-10-16» es un día, no un instante: se arma en hora local, si no Date lo corre a la noche anterior.
function diaLocal(ymd) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd || "");
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null;
}
function ymd(d) {
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
}
function hoyYmd(mas = 0) { const d = new Date(); d.setDate(d.getDate() + mas); return ymd(d); }
function diasHasta(ymdTexto) {
  const d = diaLocal(ymdTexto);
  if (!d) return null;
  const hoy = diaLocal(hoyYmd());
  return Math.round((d - hoy) / 86400000);
}
// «jueves 16/10»
function nombreDia(ymdTexto) {
  const d = diaLocal(ymdTexto);
  return d ? DIAS[d.getDay()] + " " + String(d.getDate()).padStart(2, "0") + "/" + String(d.getMonth() + 1).padStart(2, "0") : "";
}
// Cómo se dice, y de qué color: hoy y mañana resaltan, lo atrasado en rojo.
function textoSale(ymdTexto) {
  const n = diasHasta(ymdTexto);
  if (n === null) return null;
  if (n < 0) return { texto: "TENÍA QUE SALIR EL " + nombreDia(ymdTexto).toUpperCase(), clase: "atrasado" };
  if (n === 0) return { texto: "SALE HOY", clase: "hoy" };
  if (n === 1) return { texto: "SALE MAÑANA · " + nombreDia(ymdTexto).toUpperCase(), clase: "manana" };
  return { texto: "SALE EL " + nombreDia(ymdTexto).toUpperCase(), clase: "despues" };
}
// El bloque grande de la tarjeta del depósito.
function saleGrande(p) {
  const s = textoSale(p.sale);
  if (!s) return '<div class="sale-grande sin-fecha">SIN FECHA DE SALIDA</div>';
  return '<div class="sale-grande ' + s.clase + '">' + esc(s.texto) + "</div>";
}
// La versión chica, para las listas.
function chipSale(p) {
  const s = textoSale(p.sale);
  return s ? '<span class="chip sale ' + s.clase + '">' + esc(s.texto) + "</span>" : "";
}
function botonFecha(p) {
  return '<button type="button" class="btn btn-gris btn-chico" data-accion="fecha" data-id="' + p.id + '">📅 ' +
    (p.sale ? "Cambiar día" : "Poner día") + "</button>";
}
function botonSalio(p, grande) {
  return '<button type="button" class="btn btn-listo' + (grande ? "" : " btn-chico") + '" data-accion="salio" data-id="' + p.id + '">🚚 Salió</button>';
}
// El calendario: un campo de fecha del navegador, con «Hoy» y «Mañana» a mano.
function selectorFecha(valor) {
  return '<div class="fecha-salida"><input type="date" id="sale" value="' + esc(valor || "") + '">' +
    '<button type="button" class="opcion" data-dia="0">Hoy</button>' +
    '<button type="button" class="opcion" data-dia="1">Mañana</button>' +
    '<button type="button" class="opcion" data-dia="">Sin fecha</button></div>' +
    '<div class="meta" id="sale-texto"></div>';
}
function conectarFecha(caja) {
  const campo = caja.querySelector("#sale");
  const texto = () => {
    const s = textoSale(campo.value);
    caja.querySelector("#sale-texto").textContent = s ? s.texto.charAt(0) + s.texto.slice(1).toLowerCase() : "Sin fecha de salida";
  };
  caja.querySelectorAll("[data-dia]").forEach(b => b.onclick = () => {
    campo.value = b.dataset.dia === "" ? "" : hoyYmd(Number(b.dataset.dia));
    texto();
  });
  campo.addEventListener("input", texto);
  texto();
}

const cuandoPreparado = p => (p.hecho && p.hecho.en) || p.cerrado || "";
const validado = p => p.estado_odoo === "done";
function chipValidado(p) {
  return validado(p) ? '<div class="chips"><span class="chip verde">VALIDADO EN ODOO ' + esc(aLas(p.cerrado)) + "</span></div>" : "";
}
function cant(x) { return Number(x).toLocaleString("es-AR", { maximumFractionDigits: 3 }); }
function unidad(u) { return /^(unidad(es)?|units?)$/i.test((u || "").trim()) ? "unid." : (u || ""); }
function productos(n) { return n + (n === 1 ? " producto" : " productos"); }

function avisar(texto, opciones = {}) {
  const caja = $("#aviso");
  caja.className = "aviso-flotante" + (opciones.error ? " error" : "");
  caja.innerHTML = "<span>" + esc(texto) + "</span>" +
    (opciones.accion ? '<button type="button" id="aviso-accion">' + esc(opciones.accion) + "</button>" : "");
  caja.hidden = false;
  if (opciones.accion) $("#aviso-accion").onclick = () => { caja.hidden = true; opciones.alTocar(); };
  clearTimeout(avisar.t);
  avisar.t = setTimeout(() => { caja.hidden = true; }, opciones.duracion || 5000);
}

// Firefox (el de Linux Mint) no deja sonar nada hasta que alguien toca la página:
// el primer toque destraba el audio, y hasta entonces se muestra el botón para hacerlo.
let audio = null;
function destrabarAudio() {
  try {
    if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
  } catch { /* sin audio */ }
  setTimeout(pintarSonido, 300);
}
function pintarSonido() {
  const boton = $("#activar-sonido");
  boton.hidden = !(MODO === "deposito" && estado && (!audio || audio.state !== "running"));
}

function sonar() {
  try {
    if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
    const ctx = audio;
    [880, 1175].forEach((f, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = f; o.connect(g); g.connect(ctx.destination);
      const t = ctx.currentTime + i * 0.22;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.2);
      o.start(t); o.stop(t + 0.21);
    });
  } catch { /* sin audio */ }
}

// ------------------------------------------------------------------ datos

// La versión con la que se abrió esta pantalla. Si el programa se actualiza solo (actualizador.py),
// la pantalla abierta tiene el código viejo: se recarga para traer el nuevo.
let versionCargada = null;

async function refrescar() {
  try {
    estado = await api("/api/estado");
    ultimoError = null;
    if (versionCargada === null) versionCargada = estado.version;
    else if (estado.version !== versionCargada && $("#modal").hidden) { location.reload(); return; }
    detectarNuevos();
  } catch (e) {
    ultimoError = e;
  }
  pintar();
}

function detectarNuevos() {
  const ids = new Set(estado.deposito.para_preparar.map(p => p.id));
  if (vistos === null) { vistos = ids; return; }
  let hay = false;
  for (const id of ids) {
    if (!vistos.has(id)) {
      hay = true;
      nuevos.add(id);
      setTimeout(() => { nuevos.delete(id); pintar(); }, 120000);
    }
  }
  vistos = ids;
  if (hay && MODO === "deposito") { sonar(); avisar("Llegó un pedido nuevo para preparar"); }
}

async function sincronizarAhora() {
  const boton = $("#estado-sync");
  boton.classList.add("girando");
  $("#texto-sync").textContent = "Actualizando desde Odoo…";
  try {
    estado = await api("/api/sincronizar", {});
    if (!estado.ok) avisar("No se pudo actualizar desde Odoo: " + (estado.sync.error || ""), { error: true });
    detectarNuevos();
  } catch (e) {
    avisar(e.message, { error: true });
  }
  boton.classList.remove("girando");
  pintar();
}

// ------------------------------------------------------------------- pintar

function sinPantalla(html) {
  if (pintar.pestanas !== "") { $("#pestanas").innerHTML = ""; pintar.pestanas = ""; }
  firmaPintada = "";
  $("#contenido").innerHTML = html;
}

function pintar() {
  $("#titulo-modo").textContent = MODO === "deposito" ? "Depósito — Pedidos" : "Oficina — Mandar pedidos al depósito";
  pintarSync();
  pintarSonido();
  if (!estado) {
    if (ultimoError && ultimoError.status === 401) {
      sinPantalla(vacio("Esta PC no está conectada con el depósito",
        "Abrí «Conectar Oficina» en esta PC y, cuando aparezca el aviso en la PC del depósito, tocá «Permitir». Si no lo tenés, pedíselo a quien instaló el programa."));
    } else if (ultimoError) {
      sinPantalla('<div class="vacio"><div class="grande">No hay conexión con el programa del depósito</div>' +
        "Si esta es la PC del depósito, abrí el programa desde su ícono. Si no, fijate que la PC del depósito esté prendida y en la misma red.</div>");
    } else {
      sinPantalla('<div class="vacio"><div class="grande">Cargando…</div></div>');
    }
    return;
  }
  const otra = MODO === "deposito" ? "oficina" : "deposito";
  const pantallas = estado.pantallas || ["deposito", "oficina"];
  $("#cambiar-modo").hidden = !pantallas.includes(otra);
  $("#cambiar-modo").textContent = otra === "oficina" ? "Ir a la pantalla de la oficina" : "Ir a la pantalla del depósito";
  $("#cambiar-modo").href = "/" + otra;
  $("#ver-diagnostico").hidden = !pantallas.includes("oficina");
  $("#ver-ajustes").hidden = !pantallas.includes(MODO);
  pintarAvisoOdoo();
  pintarConexiones();
  $("#version").textContent = "versión " + estado.version;
  if (!pantallas.includes(MODO)) {
    return sinPantalla(MODO === "oficina"
      ? vacio("Esta es la PC del depósito", "La pantalla de la oficina se abre desde la PC de la oficina, con su link.") +
        '<p class="ayuda" style="text-align:center;margin-top:16px"><a href="/deposito">Ir a la pantalla del depósito</a></p>'
      : vacio("Esta pantalla no está habilitada en esta PC", ""));
  }

  const listas = estado[MODO];
  if (!listas[pestana]) pestana = PESTANAS[MODO][0][0];
  const pestanasHtml = PESTANAS[MODO].map(([clave, nombre]) => {
    // En la oficina, «Preparados» cuenta solo los que falta validar: los validados quedan a la vista, pero ya están.
    const n = MODO === "oficina" && clave === "preparados"
      ? listas[clave].filter(p => !validado(p)).length : listas[clave].length;
    const caliente = n > 0 && ((MODO === "deposito" && clave === "para_preparar") || (MODO === "oficina" && clave === "preparados"));
    return '<button type="button" class="pestana' + (clave === pestana ? " activa" : "") + '" data-pestana="' + clave + '">' +
      esc(nombre) + '<span class="contador' + (caliente ? " caliente" : "") + '">' + n + "</span></button>";
  }).join("");
  if (pintar.pestanas !== pestanasHtml) { $("#pestanas").innerHTML = pestanasHtml; pintar.pestanas = pestanasHtml; }

  const pendientes = estado.deposito.para_preparar.length;
  document.title = (MODO === "deposito" && pendientes ? "(" + pendientes + ") " : "") +
    (MODO === "deposito" ? "Depósito" : "Oficina") + "";

  // Redibujar la lista solo si cambió algo (o una vez por minuto, por los «hace X min»):
  // así un botón no se mueve justo cuando alguien lo va a tocar.
  const firma = pestana + JSON.stringify(listas[pestana]) + [...nuevos].join(",") + (estado.sync.error ? "!" : "");
  if (firma === firmaPintada && Date.now() - pintadoEn < 60000) return;
  firmaPintada = firma;
  pintadoEn = Date.now();

  const lista = listas[pestana];
  const pintores = MODO === "deposito"
    ? { para_preparar: pintarParaPreparar, preparados: pintarPreparadosDeposito, salieron: pintarSalieron }
    : { para_enviar: pintarParaEnviar, en_deposito: pintarEnDeposito, preparados: pintarPreparadosOficina, salieron: pintarSalieron };
  $("#contenido").innerHTML = pintores[pestana](lista);
}

// El aviso de arriba: si el programa escribe en Odoo, y si quedó algo sin guardar allá.
// Lo que espera unos segundos en la cola no se avisa: solo si no hay conexión o si Odoo lo rechazó.
function pintarAvisoOdoo() {
  const caja = $("#aviso-beta");
  const o = estado.odoo || {};
  let html = "";
  let clase = "beta";
  if (o.modo === "solo_lectura") {
    html = "<strong>Modo prueba.</strong> Los pedidos son los reales de Odoo, pero lo que se marca acá " +
      "(enviado, preparado) queda solo en el programa del depósito: no se escribe nada en Odoo.";
  } else if (o.modo === "falta_campo") {
    html = "<strong>Todavía no se guarda en Odoo:</strong> falta crear el campo «Depósito» en las órdenes de entrega. " +
      "Mientras tanto, lo que se marca queda en el programa, y pasa a Odoo solo apenas el campo exista.";
  } else if (o.modo === "escribe" && o.errores) {
    clase = "beta mal";
    // En el depósito alcanza con avisar; el detalle del error y el «Reintentar» son de la oficina.
    html = "<strong>" + (o.errores === 1 ? "Un cambio no se pudo" : o.errores + " cambios no se pudieron") +
      " guardar en Odoo.</strong> " +
      (MODO === "oficina" ? esc(o.error || "") + ' <a href="#" data-ver-historial>Ver y reintentar</a>' : "Avisale a la oficina.");
  } else if (o.modo === "escribe" && o.pendientes && estado.sync.error) {
    html = "<strong>Sin conexión con Odoo:</strong> " + (o.pendientes === 1 ? "un cambio espera" : o.pendientes + " cambios esperan") +
      " para guardarse allá. Se guardan solos cuando vuelva la conexión; mientras, el programa sigue andando.";
  }
  if (caja.innerHTML !== html) caja.innerHTML = html;
  caja.className = clase;
  caja.hidden = !html;
}

// Una PC de la oficina pide entrar con «Conectar Oficina»: se permite desde acá,
// mirando que el código sea el mismo que se ve en esa PC.
let conexionesVistas = new Set();
function pintarConexiones() {
  const caja = $("#conexiones");
  const lista = estado.conexiones || [];
  const firma = lista.map(s => s.ref).join(",");
  if (firma === pintarConexiones.firma) return;  // sin redibujar: que el botón no se mueva
  pintarConexiones.firma = firma;
  caja.hidden = !lista.length;
  caja.innerHTML = lista.map(s =>
    '<div class="conexion"><div><strong>La PC «' + esc(s.pc) + "»" + (s.usuario ? " (" + esc(s.usuario) + ")" : "") +
    " pide entrar a la pantalla de la oficina.</strong><br>" +
    'Código <span class="codigo">' + esc(s.codigo) + "</span> · IP " + esc(s.ip) +
    " · Permitila solo si en esa PC se ve el mismo código.</div>" +
    '<div class="botones"><button type="button" class="btn btn-listo" data-conexion="' + esc(s.ref) + '" data-permitir="1">Permitir</button>' +
    '<button type="button" class="btn btn-gris" data-conexion="' + esc(s.ref) + '" data-permitir="0">No</button></div></div>').join("");
  if (lista.some(s => !conexionesVistas.has(s.ref))) sonar();
  conexionesVistas = new Set(lista.map(s => s.ref));
}

async function responderConexion(boton) {
  const permitir = boton.dataset.permitir === "1";
  boton.disabled = true;
  try {
    await api("/api/conectar/responder", { ref: boton.dataset.conexion, permitir, por: quienSoy() });
    avisar(permitir ? "Listo: esa PC ya puede entrar a la pantalla de la oficina" : "No se le dio permiso a esa PC");
  } catch (e) { avisar(e.message, { error: true }); }
  refrescar();
}

function pintarSync() {
  const boton = $("#estado-sync");
  if (boton.classList.contains("girando")) return;
  boton.classList.remove("ok", "mal");
  if (ultimoError) {
    boton.classList.add("mal");
    $("#texto-sync").textContent = ultimoError.status === 401 ? "Sin acceso" : "Sin conexión con el programa";
    return;
  }
  if (!estado) return;
  const s = estado.sync;
  if (s.error) {
    boton.classList.add("mal");
    $("#texto-sync").textContent = s.ultimo_ok
      ? "Sin conexión con Odoo desde " + hace(s.ultimo_ok)
      : "Sin conexión con Odoo";
    boton.title = s.error + " — tocá para reintentar";
  } else if (s.ultimo_ok) {
    boton.classList.add("ok");
    $("#texto-sync").textContent = "Odoo al día · " + hace(s.ultimo_ok);
    boton.title = "Se actualiza solo cada " + s.cada + " segundos. Tocá para actualizar ahora.";
  } else {
    $("#texto-sync").textContent = "Conectando con Odoo…";
  }
}

function vacio(titulo, texto) {
  return '<div class="vacio"><div class="grande">' + esc(titulo) + "</div>" + esc(texto) + "</div>";
}

function chipsDe(p) {
  const env = p.envio || {};
  const c = [];
  if (p.situacion === "cancelado") c.push('<span class="chip rojo">CANCELADO EN ODOO</span>');
  else if (p.urgente) c.push('<span class="chip rojo">URGENTE</span>');
  if (p.situacion === "validado_sin_preparar" || p.situacion === "validado_sin_enviar")
    c.push('<span class="chip verde">REMITO HECHO · VALIDADO EN ODOO</span>');
  if (env.entrega === "envio") c.push('<span class="chip azul">ENVÍO</span>');
  if (env.entrega === "retira") c.push('<span class="chip">RETIRA EN EL LOCAL</span>');
  if (nuevos.has(p.id)) c.push('<span class="chip amarillo">NUEVO</span>');
  if (p.cambio) c.push('<span class="chip amarillo">CAMBIÓ EN ODOO</span>');
  return c.length ? '<div class="chips">' + c.join("") + "</div>" : "";
}

// En la oficina: si lo último que se marcó de ese pedido no llegó a Odoo.
function chipOdoo(p) {
  if (MODO !== "oficina" || !p.odoo) return "";
  if (p.odoo === "error") return '<div class="chips"><span class="chip rojo">NO SE GUARDÓ EN ODOO</span></div>';
  return estado.sync.error ? '<div class="chips"><span class="chip amarillo">SIN GUARDAR EN ODOO</span></div>' : "";
}

function alertasDe(p) { return p.alertas.map(a => '<div class="alerta">' + esc(a) + "</div>").join(""); }

// La hoja se ve dentro del programa (sin pestañas nuevas) y, si la PC tiene
// impresora, se manda directo con un toque.
function botonHoja(p, chico) {
  return '<button type="button" class="btn btn-hoja' + (chico ? " btn-chico" : "") + '" data-accion="hoja" data-id="' + p.id + '">' +
    (chico ? "Ver hoja" : "Ver la hoja") + "</button>";
}
function botonImprimir(p, texto) {
  return estado && estado.impresion
    ? '<button type="button" class="btn btn-hoja" data-accion="imprimir" data-id="' + p.id + '">🖨 ' + esc(texto || "Imprimir la hoja") + "</button>"
    : "";
}

function progresoDe(p) {
  if (!p.tildados) return "";
  const pct = Math.round(100 * p.tildados / Math.max(p.renglones, 1));
  return '<div class="meta">' + p.tildados + " de " + p.renglones + ' tildados</div><div class="progreso"><span style="width:' + pct + '%"></span></div>';
}

// ------------------------------------------------------- pantalla del depósito

function pintarParaPreparar(lista) {
  if (!lista.length) return vacio("No hay pedidos para preparar", "Cuando la oficina mande uno, aparece acá solo y suena un aviso.");
  return '<p class="ayuda">Tocá un pedido para ver qué lleva. Primero van los que salen antes; en el mismo día, los urgentes.</p>' +
    '<div class="tarjetas">' + lista.map(tarjetaDeposito).join("") + "</div>";
}

function tarjetaDeposito(p) {
  const env = p.envio || {};
  const cancelado = p.situacion === "cancelado";
  const clases = ["tarjeta", p.urgente && !cancelado ? "urgente" : "", cancelado ? "cancelada" : "", nuevos.has(p.id) ? "nueva" : ""].join(" ");
  const botones = cancelado
    ? '<button type="button" class="btn btn-gris" data-accion="archivar" data-id="' + p.id + '">Entendido, sacarlo de la lista</button>'
    : (estado.impresion ? botonImprimir(p) : '<button type="button" class="btn btn-hoja" data-accion="hoja" data-id="' + p.id + '">Ver e imprimir la hoja</button>') +
      '<button type="button" class="btn btn-listo" data-accion="listo" data-id="' + p.id + '">✓ Listo, ya lo preparé</button>';
  return '<article class="' + clases + '" data-abrir="' + p.id + '">' +
    '<div class="tarjeta-cabeza"><div class="numero">' + esc(p.pedido) + "</div>" +
    '<div class="cuando">Llegó ' + esc(hace(env.en)) + (env.por ? "<br>de " + esc(env.por) : "") + "</div></div>" +
    (cancelado ? "" : saleGrande(p)) +
    '<div class="cliente">' + esc(p.cliente) + "</div>" +
    '<div class="meta">' + productos(p.renglones) + "</div>" +
    chipsDe(p) +
    (env.nota ? '<div class="nota-oficina">' + esc(env.nota) + "</div>" : "") +
    (cancelado ? '<div class="alerta">Se canceló en Odoo: no lo prepares.</div>' : alertasDe(p)) +
    (p.situacion === "validado_sin_preparar" ? '<div class="meta">La oficina ya hizo el remito. Preparalo igual y marcalo cuando esté.</div>' : "") +
    (p.cambio ? '<div class="alerta">Cambió en Odoo después de que te lo mandaron. Mirá la hoja de nuevo.</div>' : "") +
    progresoDe(p) +
    '<div class="botones">' + botones +
    (p.cambio ? '<button type="button" class="btn btn-gris btn-chico" data-accion="visto" data-id="' + p.id + '">Ya vi el cambio</button>' : "") +
    "</div></article>";
}

function pintarPreparadosDeposito(lista) {
  if (!lista.length) return vacio("No hay pedidos preparados esperando salir", "Cuando termines uno, queda acá hasta que salga.");
  return '<p class="ayuda">Lo preparado que todavía no salió, por el día que sale. Cuando sale, la oficina lo marca y pasa a «Salieron». ' +
    "Si marcaste uno por error, «Deshacer» (los validados en Odoo quedan fijos).</p>" +
    '<div class="lista">' + lista.map(filaPreparado).join("") + "</div>";
}

function filaPreparado(p) {
  const h = p.hecho;
  let quien = h ? "Preparado por " + h.por + " · " + hace(h.en) : "La oficina lo cerró en Odoo antes de que se marcara acá";
  let situacion = "";
  if (p.situacion === "cancelado") situacion = "Cancelado en Odoo";
  else if (!validado(p)) situacion = "Falta que la oficina lo cierre en Odoo";
  const clase = p.situacion === "cancelado" ? "cancelada" : "ok";
  const cancelado = p.situacion === "cancelado";
  return '<div class="fila ' + clase + '">' +
    '<div class="numero">' + esc(p.pedido) + "</div>" +
    '<div><div class="cliente">' + esc(p.cliente) + "</div>" +
    (cancelado ? "" : '<div class="chips">' + chipSale(p) + "</div>") +
    '<div class="meta">' + esc(quien) + "</div>" +
    (h && h.faltantes ? '<div class="alerta">Faltó: ' + esc(h.faltantes) + "</div>" : "") +
    (situacion ? '<div class="meta">' + esc(situacion) + "</div>" : "") + chipValidado(p) + "</div>" +
    '<div class="acciones">' + botonHoja(p, true) +
    (p.situacion === "preparado" ? '<button type="button" class="btn btn-gris btn-chico" data-accion="deshacer" data-id="' + p.id + '">Deshacer</button>' : "") +
    "</div></div>";
}

// -------------------------------------------------------- pantalla de la oficina

function pintarParaEnviar(lista) {
  if (!lista.length) return vacio("No hay órdenes de entrega abiertas", "Cuando se confirme un pedido de venta en Odoo, su entrega aparece acá.");
  const abiertas = lista.filter(p => !validado(p));
  const validadas = lista.filter(validado);
  const recientes = abiertas.filter(p => diasDesde(p.creado) <= 7);
  const viejos = abiertas.filter(p => diasDesde(p.creado) > 7);
  let html = '<p class="ayuda">Las órdenes de entrega abiertas en Odoo que todavía no mandaste al depósito. Elegí cuáles tienen que preparar. ' +
    'Si sale sin que el depósito lo prepare (va directo del proveedor, o se armó en el mostrador), «Salió sin depósito» lo pasa a «Salieron».</p>';
  if (recientes.length) html += '<div class="grupo-titulo">De los últimos 7 días</div><div class="lista">' + recientes.map(filaParaEnviar).join("") + "</div>";
  if (viejos.length) html += '<div class="grupo-titulo">Más viejas — revisá si siguen pendientes (' + viejos.length + ")</div>" +
    '<div class="lista">' + viejos.map(filaParaEnviar).join("") + "</div>";
  if (validadas.length) html += '<div class="grupo-titulo">Ya validadas en Odoo, sin pasar por el depósito (' + validadas.length + ")</div>" +
    '<p class="ayuda">Si hiciste el remito antes de que el depósito lo prepare, mandalo igual: lo ven con «Remito hecho».</p>' +
    '<div class="lista">' + validadas.map(filaParaEnviar).join("") + "</div>";
  return html;
}

function filaParaEnviar(p) {
  const meta = [productos(p.renglones), validado(p) ? "validado " + hace(p.cerrado) : "confirmado " + hace(p.creado)];
  if (p.vendedor) meta.push(p.vendedor);
  if (p.tiene_costo_envio) meta.push("tiene costo de envío");
  return '<div class="fila' + (p.urgente ? " urgente" : "") + '">' +
    '<div class="numero">' + esc(p.pedido) + "</div>" +
    '<div><div class="cliente">' + esc(p.cliente) + '</div><div class="meta">' + esc(meta.join(" · ")) + "</div>" + alertasDe(p) + chipOdoo(p) + "</div>" +
    '<div class="acciones">' + botonHoja(p, true) +
    '<button type="button" class="btn btn-gris btn-chico" data-accion="salio-directo" data-id="' + p.id + '" ' +
    'title="Lo autorizás vos: pasa a «Salieron» sin que el depósito lo prepare">🚚 Salió sin depósito</button>' +
    '<button type="button" class="btn btn-azul btn-chico" data-accion="enviar" data-id="' + p.id + '">Mandar al depósito ›</button></div></div>';
}

function pintarEnDeposito(lista) {
  if (!lista.length) return vacio("El depósito no tiene pedidos pendientes", "Mandá uno desde «Para enviar».");
  return '<p class="ayuda">Lo que el depósito tiene para preparar, en el orden en que lo ven ellos.</p><div class="lista">' + lista.map(p => {
    const env = p.envio || {};
    const meta = ["Mandado " + hace(env.en) + (env.por ? " por " + env.por : ""), productos(p.renglones)];
    const fecha = p.situacion === "cancelado" ? "" : '<div class="chips">' + (chipSale(p) || '<span class="chip">SIN FECHA DE SALIDA</span>') + "</div>";
    if (env.entrega) meta.push(env.entrega === "envio" ? "envío" : "retira en el local");
    const cancelado = p.situacion === "cancelado";
    return '<div class="fila' + (cancelado ? " cancelada" : p.urgente ? " urgente" : "") + '">' +
      '<div class="numero">' + esc(p.pedido) + "</div>" +
      '<div><div class="cliente">' + esc(p.cliente) + "</div>" + fecha + '<div class="meta">' + esc(meta.join(" · ")) + "</div>" + chipsDe(p) + chipOdoo(p) +
      (env.nota ? '<div class="meta">Nota: ' + esc(env.nota) + "</div>" : "") +
      (cancelado ? '<div class="alerta">Se canceló en Odoo. El depósito lo ve en rojo hasta que lo saque.</div>' : "") +
      progresoDe(p) + "</div>" +
      '<div class="acciones">' + botonHoja(p, true) + (cancelado ? "" : botonFecha(p)) +
      (validado(p) ? "" : '<button type="button" class="btn btn-gris btn-chico" data-accion="quitar" data-id="' + p.id + '">Sacar del depósito</button>') +
      "</div></div>";
  }).join("") + "</div>";
}

function pintarPreparadosOficina(lista) {
  if (!lista.length) return vacio("No hay pedidos preparados esperando", "Cuando el depósito termine uno, aparece acá para que lo cierres en Odoo.");
  return '<p class="ayuda">El depósito ya los preparó y todavía no salieron, por el día que salen. Validar en Odoo (para el remito) ' +
    "no los saca de acá: salen cuando alguien toca «Salió».</p>" + '<div class="lista">' + lista.map(p => {
    const h = p.hecho;
    const boton = validado(p)
      ? '<a class="btn btn-hoja btn-chico" href="' + esc(p.link_odoo) + '" target="_blank" rel="noopener">Ver en Odoo</a>'
      : '<a class="btn btn-azul btn-chico" href="' + esc(p.link_odoo) + '" target="_blank" rel="noopener">Abrir en Odoo para validar ›</a>';
    return '<div class="fila ok"><div class="numero">' + esc(p.pedido) + "</div>" +
      '<div><div class="cliente">' + esc(p.cliente) + '</div><div class="chips">' + (chipSale(p) || '<span class="chip">SIN FECHA DE SALIDA</span>') + "</div>" +
      '<div class="meta">Preparado por ' + esc(h.por) + " · " + esc(hace(h.en)) + "</div>" +
      (h.faltantes ? '<div class="alerta">Faltó: ' + esc(h.faltantes) + "</div>" : '<div class="meta">Completo, no faltó nada</div>') +
      chipValidado(p) + chipOdoo(p) + "</div>" +
      '<div class="acciones">' + botonHoja(p, true) + boton + botonFecha(p) + botonSalio(p) + "</div></div>";
  }).join("") + "</div>";
}

function pintarSalieron(lista) {
  if (!lista.length) return vacio("Nada salió en los últimos 7 días", "Cuando un pedido preparado sale, tocás «Salió» y queda acá, por día y con la hora.");
  return '<p class="ayuda">Lo que salió en los últimos 7 días, por día y con la hora.' +
    (MODO === "oficina" ? " Si se marcó por error, «No salió» lo devuelve a preparados (o a «Para enviar», si no pasó por el depósito)." : "") + "</p>" +
    porDia(lista, p => p.salio.en, p => {
      const s = p.salio;
      const prep = p.hecho ? "Preparado por " + p.hecho.por + " · " + hace(p.hecho.en)
        : "Sin pasar por el depósito" + (p.envio && p.envio.entrega === "envio" ? " · con envío" : p.envio && p.envio.entrega === "retira" ? " · lo retiró el cliente" : "");
      const odoo = validado(p) ? chipValidado(p)
        : (MODO === "oficina" ? '<div class="chips"><span class="chip amarillo">FALTA VALIDAR EN ODOO</span></div>' : "");
      return '<div class="fila ok"><div class="numero">' + esc(p.pedido) + "</div>" +
        '<div><div class="cliente">' + esc(p.cliente) + '</div><div class="meta"><strong>Salió ' + esc(aLas(s.en)) + "</strong>" +
        (s.por ? " · lo marcó " + esc(s.por) : "") + (p.sale ? " · tenía que salir el " + esc(nombreDia(p.sale)) : "") + "</div>" +
        (prep ? '<div class="meta">' + esc(prep) + "</div>" : "") + odoo + chipOdoo(p) + "</div>" +
        '<div class="acciones">' + botonHoja(p, true) +
        (MODO === "oficina" ? '<a class="btn btn-hoja btn-chico" href="' + esc(p.link_odoo) + '" target="_blank" rel="noopener">Ver en Odoo</a>' : "") +
        // Marcar o deshacer «Salió» es solo de la oficina.
        (MODO === "oficina" ? '<button type="button" class="btn btn-gris btn-chico" data-accion="no-salio" data-id="' + p.id + '">No salió</button>' : "") +
        "</div></div>";
    });
}

// «Salió»: lo marca solo la oficina, con el nombre de quien está en esa PC.
async function marcarSalio(id) {
  const p = buscar(id);
  if (!p) return;
  if (!confirm("¿" + p.pedido + " (" + p.cliente + ") ya salió del depósito?")) return;
  const por = quienSoy();
  try { await api("/api/salio", { id, por }); } catch (e) { return avisar(e.message, { error: true }); }
  avisar(p.pedido + " salió", {
    accion: "Deshacer", duracion: 10000,
    alTocar: () => accion("no-salio", id, por, p.pedido + " volvió a preparados"),
  });
  refrescar();
}

// «Salió sin depósito» (1.4.1): la oficina lo autoriza sin que el depósito lo prepare.
function abrirSalioDirecto(id) {
  const p = buscar(id);
  if (!p) return;
  const nombres = (estado.personas || {}).oficina || [];
  const ultimo = leer("oficina") || "";
  const elegido = nombres.includes(ultimo) ? ultimo : (nombres.length === 1 ? nombres[0] : "");
  let entrega = p.tiene_costo_envio ? "envio" : "";
  abrirModal(
    "<h2>" + esc(p.pedido) + " sale sin pasar por el depósito</h2>" +
    '<div class="sub">' + esc(p.cliente) + " · " + productos(p.renglones) + (p.vendedor ? " · " + esc(p.vendedor) : "") + "</div>" +
    '<p class="ayuda">Pasa directo a «Salieron»: el depósito no lo ve para preparar y nadie lo marca preparado. ' +
    "En Odoo queda «Salió», con una nota de quién lo autorizó.</p>" +
    '<div class="pregunta">¿Cómo se entregó?</div><div class="opciones">' +
    '<button type="button" class="opcion' + (entrega === "retira" ? " elegida" : "") + '" data-entrega="retira">Lo retiró el cliente</button>' +
    '<button type="button" class="opcion' + (entrega === "envio" ? " elegida" : "") + '" data-entrega="envio">Con envío</button></div>' +
    (p.tiene_costo_envio ? '<div class="meta" style="margin-top:6px">El pedido tiene costo de envío, por eso aparece «Con envío» elegido.</div>' : "") +
    '<div class="pregunta">¿Quién lo autoriza?</div>' + selectorPersonas("oficina", elegido) +
    '<div class="pie-modal"><button type="button" class="btn btn-gris" data-cerrar>Cancelar</button>' +
    '<button type="button" class="btn btn-listo" id="confirmar-directo">🚚 Salió</button></div>');
  const caja = $("#modal-caja");
  conectarSelector(caja);
  caja.querySelectorAll("[data-entrega]").forEach(b => b.onclick = () => {
    entrega = b.dataset.entrega;
    caja.querySelectorAll("[data-entrega]").forEach(x => x.classList.remove("elegida"));
    b.classList.add("elegida");
  });
  $("#confirmar-directo").onclick = async () => {
    if (!entrega) return avisar("Elegí si lo retiró el cliente o fue con envío", { error: true });
    const por = nombreElegido(caja);
    if (!por) return avisar("Tocá tu nombre, o «+ Otra persona» y escribilo", { error: true });
    await sumarSiEsNueva(caja, "oficina", por);
    try { await api("/api/salio-directo", { id, por, entrega }); } catch (e) { return avisar(e.message, { error: true }); }
    guardar("oficina", por);
    cerrarModal();
    avisar(p.pedido + " salió sin pasar por el depósito", {
      accion: "Deshacer", duracion: 10000,
      alTocar: () => accion("no-salio", id, por, p.pedido + " volvió a «Para enviar»"),
    });
    refrescar();
  };
}

function abrirFecha(id) {
  const p = buscar(id);
  if (!p) return;
  abrirModal(
    "<h2>¿Qué día sale " + esc(p.pedido) + "?</h2>" +
    '<div class="sub">' + esc(p.cliente) + (p.sale ? " · hoy dice: " + esc(nombreDia(p.sale)) : " · todavía sin fecha") + "</div>" +
    selectorFecha(p.sale || hoyYmd()) +
    '<div class="pie-modal"><button type="button" class="btn btn-gris" data-cerrar>Cancelar</button>' +
    '<button type="button" class="btn btn-azul" id="confirmar-fecha">Guardar</button></div>');
  const caja = $("#modal-caja");
  conectarFecha(caja);
  $("#confirmar-fecha").onclick = async () => {
    const sale = $("#sale").value;
    try { await api("/api/salida", { id, sale, por: quienSoy() }); } catch (e) { return avisar(e.message, { error: true }); }
    cerrarModal();
    avisar(p.pedido + (sale ? " sale el " + nombreDia(sale) : " quedó sin fecha de salida"));
    refrescar();
  };
}

// ------------------------------------------------------------------ ventanas

function abrirModal(html, ancho) {
  const caja = $("#modal-caja");
  caja.className = "modal" + (ancho ? " ancho" : "");
  caja.innerHTML = html;
  $("#modal").hidden = false;
  const foco = caja.querySelector("[autofocus]");
  if (foco) foco.focus();
}
function cerrarModal() { $("#modal").hidden = true; $("#modal-caja").innerHTML = ""; }

function buscar(id) {
  for (const lista of Object.values(estado[MODO])) {
    const p = lista.find(x => x.id === id);
    if (p) return p;
  }
  return null;
}

async function abrirDetalle(id) {
  let p;
  try { p = await api("/api/pedido/" + id); } catch (e) { return avisar(e.message, { error: true }); }
  const env = p.envio || {};
  const tildes = new Set(p.tildes);
  const datos = [["Cliente", p.cliente]];
  if (env.entrega) datos.push(["Entrega", env.entrega === "envio" ? "Envío" : "Retira en el local"]);
  if (env.entrega === "envio" && p.direccion) datos.push(["Dirección", p.direccion]);
  if (p.notas_entrega.length) datos.push(["Datos de entrega", p.notas_entrega.join(" · ")]);
  if (env.en) datos.push(["Llegó al depósito", hace(env.en) + (env.por ? " · " + env.por : "")]);
  if (p.sale) datos.push(["Sale", nombreDia(p.sale)]);
  if (p.salio) datos.push(["Salió", hace(p.salio.en) + (p.salio.por ? " · " + p.salio.por : "")]);
  let filas = "";
  for (const f of p.filas) {
    if (f.tipo === "producto") {
      const t = tildes.has(f.move_id);
      filas += '<div class="renglon' + (t ? " tildado" : "") + '" data-move="' + f.move_id + '" data-pedido="' + p.id + '" role="checkbox" aria-checked="' + t + '">' +
        '<div class="tilde">' + (t ? "✓" : "") + "</div>" +
        '<div class="cant">' + cant(f.cantidad) + "<small>" + esc(unidad(f.unidad)) + "</small></div>" +
        '<div><div class="producto-nombre">' + esc(f.producto) + "</div>" +
        (f.codigo ? '<div class="producto-codigo">Código ' + esc(f.codigo) + "</div>" : "") +
        f.detalle.map(d => '<div class="producto-detalle">» ' + esc(d) + "</div>").join("") +
        (f.falta_medida ? '<div class="alerta">Falta la medida: consultá a la oficina antes de cortar</div>' : "") +
        "</div></div>";
    } else if (f.tipo === "nota") {
      filas += '<div class="nota-renglon">NOTA: ' + esc(f.texto) + "</div>";
    } else {
      filas += '<div class="seccion-renglon">' + esc(f.texto) + "</div>";
    }
  }
  const puedeMarcar = MODO === "deposito" && (p.situacion === "en_deposito" || p.situacion === "validado_sin_preparar");
  abrirModal(
    "<h2>Pedido " + esc(p.pedido) + "</h2>" +
    '<div class="sub">' + productos(p.renglones) + " · orden de entrega " + esc(p.ref) + "</div>" +
    chipsDe({ ...p, urgente: env.urgente || p.urgente_odoo }) +
    '<div class="datos">' + datos.map(([r, v]) => '<div class="dato"><div class="rotulo">' + esc(r) + '</div><div class="valor">' + esc(v) + "</div></div>").join("") + "</div>" +
    (env.nota ? '<div class="nota-oficina">Nota de la oficina: ' + esc(env.nota) + "</div>" : "") +
    (p.cambio ? '<div class="caja-alerta">Este pedido cambió en Odoo después de que lo mandaron al depósito. Lo que ves acá es la versión nueva.</div>' : "") +
    p.alertas.map(a => '<div class="caja-alerta">' + esc(a) + "</div>").join("") +
    (puedeMarcar ? '<p class="ayuda" style="margin-top:14px">Tocá cada renglón a medida que lo juntás (es solo una ayuda: no hace falta tildar todo).</p>' : '<div style="height:14px"></div>') +
    '<div class="renglones">' + filas + "</div>" +
    (p.notas_otras.length ? '<div class="caja-alerta" style="background:#F1F4F8;color:inherit;border-color:#C9D1DC">Otras notas del pedido (están junto a productos que salieron en otra entrega; revisá si alguna aplica):<br>' + p.notas_otras.map(esc).join("<br>") + "</div>" : "") +
    '<div class="pie-modal"><button type="button" class="btn btn-gris" data-cerrar>Cerrar</button>' +
    botonHoja(p) + (MODO === "deposito" ? botonImprimir(p, "Imprimir") : "") +
    (puedeMarcar ? '<button type="button" class="btn btn-listo" data-accion="listo" data-id="' + p.id + '">✓ Listo, ya lo preparé</button>' : "") +
    "</div>", true);
}

// «¿Quién…?»: un botón por persona de la lista y «+ Otra persona» para alguien
// nuevo, que queda sumado a la lista: para agregar a alguien no hay que reinstalar.
function selectorPersonas(rol, elegido) {
  const nombres = ((estado && estado.personas) || {})[rol] || [];
  const sinNadie = !nombres.length;
  return '<div class="opciones" data-selector="' + rol + '">' +
    nombres.map(n => '<button type="button" class="opcion' + (n === elegido ? " elegida" : "") +
      '" data-nombre="' + esc(n) + '">' + esc(n) + "</button>").join("") +
    '<button type="button" class="opcion opcion-otra' + (sinNadie ? " elegida" : "") + '" data-otra>+ Otra persona</button></div>' +
    '<div class="otra-persona"' + (sinNadie ? "" : " hidden") + ">" +
    '<input type="text" id="otra-nombre" maxlength="40" placeholder="Nombre" autocomplete="off">' +
    '<label class="guardar-lista"><input type="checkbox" id="otra-guardar" checked> Sumarla a la lista para la próxima</label></div>';
}

function conectarSelector(caja) {
  const otra = caja.querySelector("[data-otra]");
  const panel = caja.querySelector(".otra-persona");
  caja.querySelectorAll("[data-nombre]").forEach(b => b.onclick = () => {
    caja.querySelectorAll("[data-nombre], [data-otra]").forEach(x => x.classList.remove("elegida"));
    b.classList.add("elegida");
    panel.hidden = true;
  });
  otra.onclick = () => {
    caja.querySelectorAll("[data-nombre]").forEach(x => x.classList.remove("elegida"));
    otra.classList.add("elegida");
    panel.hidden = false;
    caja.querySelector("#otra-nombre").focus();
  };
}

function nombreElegido(caja) {
  const boton = caja.querySelector("[data-nombre].elegida");
  if (boton) return boton.dataset.nombre;
  if (!caja.querySelector("[data-otra].elegida")) return "";
  return caja.querySelector("#otra-nombre").value.trim().replace(/\s+/g, " ");
}

// Si eligió «+ Otra persona» y dejó tildado «Sumarla a la lista», queda guardada.
async function sumarSiEsNueva(caja, rol, nombre) {
  if (!caja.querySelector("[data-otra].elegida") || !caja.querySelector("#otra-guardar").checked) return;
  try {
    const r = await api("/api/personas", { accion: "agregar", rol, nombre, por: nombre });
    if (estado) estado.personas = r.personas;
  } catch (e) { avisar(e.message, { error: true }); }
}

function quienSoy() {
  return leer(MODO === "deposito" ? "operario" : "oficina") || (MODO === "deposito" ? "Depósito" : "Oficina");
}

function abrirListo(id) {
  const p = buscar(id);
  if (!p) return;
  // La PC del depósito es de todos: no se elige solo el último que marcó, salvo que haya uno solo.
  const nombres = (estado.personas || {}).deposito || [];
  const elegido = nombres.length === 1 ? nombres[0] : "";
  abrirModal(
    "<h2>¿Terminaste de preparar " + esc(p.pedido) + "?</h2>" +
    '<div class="sub">' + esc(p.cliente) + " · " + productos(p.renglones) + "</div>" +
    '<div class="pregunta">¿Quién lo preparó?</div>' + selectorPersonas("deposito", elegido) +
    '<div class="pregunta">¿Faltó algo?</div>' +
    '<div class="opciones"><button type="button" class="opcion elegida" data-falto="no">No, está completo</button>' +
    '<button type="button" class="opcion" data-falto="si">Sí, faltó algo</button></div>' +
    '<textarea id="que-falto" maxlength="500" placeholder="¿Qué faltó? Por ejemplo: faltan 2 chapas de 4,5 m" hidden></textarea>' +
    '<div class="pie-modal"><button type="button" class="btn btn-gris" data-cerrar>Cancelar</button>' +
    '<button type="button" class="btn btn-listo" id="confirmar-listo">✓ Confirmar</button></div>');
  const caja = $("#modal-caja");
  conectarSelector(caja);
  caja.querySelectorAll("[data-falto]").forEach(b => b.onclick = () => {
    caja.querySelectorAll("[data-falto]").forEach(x => x.classList.remove("elegida", "roja"));
    b.classList.add("elegida");
    if (b.dataset.falto === "si") b.classList.add("roja");
    $("#que-falto").hidden = b.dataset.falto !== "si";
    if (b.dataset.falto === "si") $("#que-falto").focus();
  });
  $("#confirmar-listo").onclick = async () => {
    const por = nombreElegido(caja);
    if (!por) return avisar("Tocá tu nombre, o «+ Otra persona» y escribilo", { error: true });
    const falto = caja.querySelector("[data-falto].elegida").dataset.falto === "si";
    const faltantes = falto ? $("#que-falto").value.trim() : "";
    if (falto && !faltantes) return avisar("Escribí qué faltó", { error: true });
    await sumarSiEsNueva(caja, "deposito", por);
    try {
      await api("/api/hecho", { id, por, faltantes });
    } catch (e) { return avisar(e.message, { error: true }); }
    guardar("operario", por);
    cerrarModal();
    avisar(p.pedido + " quedó como preparado", {
      accion: "Deshacer", duracion: 10000,
      alTocar: () => accion("deshacer", id, por, "Listo: " + p.pedido + " volvió a «Para preparar»"),
    });
    refrescar();
  };
}

function abrirEnviar(id) {
  const p = buscar(id);
  if (!p) return;
  // La PC de la oficina es de una persona: queda elegido su nombre (el último que usó, o el único de la lista).
  const nombres = (estado.personas || {}).oficina || [];
  const ultimo = leer("oficina") || "";
  const elegido = nombres.includes(ultimo) ? ultimo : (nombres.length === 1 ? nombres[0] : "");
  let urgente = false;
  let entrega = p.tiene_costo_envio ? "envio" : "retira";
  // Por defecto, la entrega prometida del pedido de venta si todavía no pasó; si no, hoy.
  const prometida = p.entrega_prometida ? ymd(new Date(p.entrega_prometida)) : "";
  const saleInicial = prometida && prometida >= hoyYmd() ? prometida : hoyYmd();
  const falta = p.alertas.length
    ? '<div class="caja-alerta">' + p.alertas.map(esc).join("<br>") +
      ". Cargá la medida en Odoo como nota debajo del renglón, o escribila abajo en la nota para el depósito.</div>"
    : "";
  abrirModal(
    "<h2>Mandar " + esc(p.pedido) + " al depósito</h2>" +
    '<div class="sub">' + esc(p.cliente) + " · " + productos(p.renglones) + (p.vendedor ? " · " + esc(p.vendedor) : "") + "</div>" + falta +
    '<div class="pregunta">¿Es urgente?</div><div class="opciones">' +
    '<button type="button" class="opcion elegida" data-urgente="no">No</button>' +
    '<button type="button" class="opcion" data-urgente="si">Sí, es urgente</button></div>' +
    '<div class="pregunta">¿Cómo se entrega?</div><div class="opciones">' +
    '<button type="button" class="opcion' + (entrega === "retira" ? " elegida" : "") + '" data-entrega="retira">Retira en el local</button>' +
    '<button type="button" class="opcion' + (entrega === "envio" ? " elegida" : "") + '" data-entrega="envio">Envío</button></div>' +
    (p.tiene_costo_envio ? '<div class="meta" style="margin-top:6px">El pedido tiene costo de envío, por eso aparece «Envío» elegido.</div>' : "") +
    '<div class="pregunta">¿Qué día sale?</div>' + selectorFecha(saleInicial) +
    (prometida ? '<div class="meta">Entrega prometida en el pedido: ' + esc(nombreDia(prometida)) + "</div>" : "") +
    '<div class="pregunta">Nota para el depósito <span class="meta">(opcional)</span></div>' +
    '<textarea id="nota" maxlength="500" placeholder="Por ejemplo: cortar a 3,20 m · cargar primero las chapas · pasa a las 15 h"></textarea>' +
    '<div class="pregunta">¿Quién lo manda?</div>' + selectorPersonas("oficina", elegido) +
    '<div class="pie-modal">' + botonHoja(p) +
    '<button type="button" class="btn btn-gris" data-cerrar>Cancelar</button>' +
    '<button type="button" class="btn btn-azul" id="confirmar-envio">Mandar al depósito ›</button></div>');
  const caja = $("#modal-caja");
  conectarSelector(caja);
  conectarFecha(caja);
  caja.querySelectorAll("[data-urgente]").forEach(b => b.onclick = () => {
    urgente = b.dataset.urgente === "si";
    caja.querySelectorAll("[data-urgente]").forEach(x => x.classList.remove("elegida", "roja"));
    b.classList.add("elegida");
    if (urgente) b.classList.add("roja");
  });
  caja.querySelectorAll("[data-entrega]").forEach(b => b.onclick = () => {
    entrega = b.dataset.entrega;
    caja.querySelectorAll("[data-entrega]").forEach(x => x.classList.remove("elegida"));
    b.classList.add("elegida");
  });
  $("#confirmar-envio").onclick = async () => {
    const por = nombreElegido(caja);
    if (!por) return avisar("Tocá tu nombre, o «+ Otra persona» y escribilo", { error: true });
    await sumarSiEsNueva(caja, "oficina", por);
    try {
      await api("/api/enviar", { id, por, urgente, entrega, nota: $("#nota").value.trim(), sale: $("#sale").value });
    } catch (e) { return avisar(e.message, { error: true }); }
    guardar("oficina", por);
    cerrarModal();
    avisar(p.pedido + " ya está en el depósito", {
      accion: "Deshacer", duracion: 10000,
      alTocar: () => accion("quitar", id, por, p.pedido + " volvió a «Para enviar»"),
    });
    refrescar();
  };
}

// ------------------------------------------------------------------ ajustes

async function abrirAjustes() {
  let a;
  try { a = await api("/api/ajustes"); } catch (e) { return avisar(e.message, { error: true }); }
  const pantallas = estado.pantallas || ["deposito", "oficina"];
  const lista = rol => '<div class="personas">' + (a.personas[rol].length
      ? a.personas[rol].map(n => '<span class="persona">' + esc(n) +
          '<button type="button" class="quitar-persona" data-quitar="' + esc(n) + '" data-rol="' + rol +
          '" aria-label="Sacar a ' + esc(n) + '">✕</button></span>').join("")
      : '<span class="meta">Nadie todavía.</span>') + "</div>" +
    '<div class="agregar-persona"><input type="text" maxlength="40" placeholder="Nombre" data-nuevo="' + rol + '" autocomplete="off">' +
    '<button type="button" class="btn btn-azul btn-chico" data-agregar="' + rol + '">Agregar</button></div>';

  let html = "<h2>Ajustes</h2>";
  if (pantallas.includes("deposito")) {
    html += "<h3>Personas del depósito</h3>" +
      '<p class="meta">Son los botones de «¿Quién lo preparó?». Alguien nuevo también se puede sumar en el momento, con «+ Otra persona».</p>' + lista("deposito");
  }
  if (pantallas.includes("oficina")) {
    html += "<h3>Personas de la oficina</h3>" +
      '<p class="meta">Son los botones de «¿Quién lo manda?». En cada PC queda elegido el último que mandó; si hay una sola persona, queda elegida siempre.</p>' + lista("oficina");
  }
  const i = a.impresion;
  if (i) {
    html += "<h3>Impresora del depósito</h3>";
    if (!i.disponible) {
      html += '<p class="meta">Esta PC no tiene impresión directa (falta CUPS). La hoja se imprime desde el visor.</p>';
    } else {
      const opciones = [["", "La predeterminada de la PC" + (i.predeterminada ? " (" + i.predeterminada + ")" : "")]]
        .concat(i.impresoras.map(n => [n, n]));
      html += '<p class="meta">Las hojas salen solo por la que elijas acá. Si en la lista aparece también la de la oficina (Linux Mint agrega solas las de la red), elegí la del depósito.</p>' +
        '<div class="opciones">' + opciones.map(([valor, texto]) =>
          '<button type="button" class="opcion' + (valor === i.elegida ? " elegida" : "") + '" data-impresora="' + esc(valor) + '">' + esc(texto) + "</button>").join("") + "</div>" +
        '<p class="meta" style="margin-top:10px">Ahora imprime en: <strong>' + esc(i.en_uso || "ninguna: no hay predeterminada") + "</strong></p>" +
        '<button type="button" class="btn btn-hoja" id="imprimir-prueba">🖨 Imprimir hoja de prueba</button>' +
        '<p class="meta">La hoja de prueba tiene una barra negra y una regla: si la impresora deja una copia clara más abajo («fantasma»), se mide a cuántos centímetros aparece.</p>';
    }
  }
  const c = a.conectar;
  if (c) {
    html += "<h3>Conectar la PC de la oficina</h3>";
    html += c.abierto
      ? '<p class="meta">En la PC de la oficina, abrí «Conectar Oficina» (el archivo .cmd, con doble clic). ' +
        "Si no lo tenés a mano, en esa PC abrí Edge y escribí " +
        c.direcciones.map(d => "<strong>" + esc(d) + "/conectar</strong>").join(" o ") +
        ". Cuando arriba de esta pantalla aparezca el aviso con el código, tocá «Permitir».</p>"
      : '<p class="meta">Este programa no está abierto a la red: la pantalla de la oficina se usa en esta misma PC.</p>';
  }
  html += '<div class="pie-modal"><button type="button" class="btn btn-gris" data-cerrar>Cerrar</button></div>';
  abrirModal(html, true);

  const caja = $("#modal-caja");
  caja.querySelectorAll("[data-agregar]").forEach(b => {
    const rol = b.dataset.agregar;
    const input = caja.querySelector('[data-nuevo="' + rol + '"]');
    const agregar = async () => {
      const nombre = input.value.trim();
      if (!nombre) return input.focus();
      try { await api("/api/personas", { accion: "agregar", rol, nombre, por: quienSoy() }); }
      catch (e) { return avisar(e.message, { error: true }); }
      avisar(nombre + " quedó en la lista");
      await refrescar();
      abrirAjustes();
    };
    b.onclick = agregar;
    input.onkeydown = ev => { if (ev.key === "Enter") agregar(); };
  });
  caja.querySelectorAll("[data-quitar]").forEach(b => b.onclick = async () => {
    if (!confirm("¿Sacar a " + b.dataset.quitar + " de la lista?")) return;
    try { await api("/api/personas", { accion: "quitar", rol: b.dataset.rol, nombre: b.dataset.quitar, por: quienSoy() }); }
    catch (e) { return avisar(e.message, { error: true }); }
    await refrescar();
    abrirAjustes();
  });
  caja.querySelectorAll("[data-impresora]").forEach(b => b.onclick = async () => {
    try { await api("/api/impresora", { nombre: b.dataset.impresora, por: quienSoy() }); }
    catch (e) { return avisar(e.message, { error: true }); }
    avisar("Listo: las hojas salen por " + (b.dataset.impresora || "la predeterminada de la PC"));
    await refrescar();
    abrirAjustes();
  });
  const prueba = caja.querySelector("#imprimir-prueba");
  if (prueba) prueba.onclick = async () => {
    prueba.disabled = true;
    try {
      const r = await api("/api/imprimir-prueba", {});
      avisar("Mandé la hoja de prueba a " + r.impresora);
    } catch (e) { avisar(e.message, { error: true, duracion: 9000 }); }
    setTimeout(() => { prueba.disabled = false; }, 3000);
  };
}

async function abrirDiagnostico() {
  let eventos;
  try { eventos = await api("/api/eventos"); } catch (e) { return avisar(e.message, { error: true }); }
  const o = estado.odoo || {};
  const nombres = { enviar: "Mandado al depósito", quitar: "Sacado del depósito", hecho: "Marcado como preparado",
                    deshacer: "Preparado deshecho", visto: "Cambio visto", archivar: "Cancelado sacado de la lista",
                    persona_agregar: "Persona agregada", persona_quitar: "Persona sacada", ajuste: "Ajuste cambiado",
                    desde_odoo: "Cambiado en Odoo", conciliar: "Pasado a Odoo", conectar_pc: "PC de la oficina",
                    salida: "Día de salida", salio: "Salió", no_salio: "«Salió» deshecho",
                    salida_desde_odoo: "Día de salida cambiado en Odoo", conciliar_salida: "Día de salida pasado a Odoo" };
  const valores = { enviado: "En el depósito", preparado: "Preparado", salio: "Salió", "": "fuera de la lista" };
  const de = ev => {
    const d = ev.detalle || {};
    if (ev.accion === "conectar_pc") return d.pc + " (" + d.ip + "): " + (d.permitido ? "se le dio permiso" : "no se le dio permiso");
    if (ev.accion === "desde_odoo") return ev.pedido + ": " + (valores[d.valor] || d.valor);
    if (ev.pedido) return ev.pedido;
    if (d.nombre) return d.nombre + " (" + d.rol + ")";
    return Object.entries(d).map(([k, v]) => k + ": " + (v || "predeterminada")).join(", ");
  };
  const llamada = c => c.metodo === "write"
    ? c.modelo + ".write(" + JSON.stringify(c.ids) + ", " + JSON.stringify(c.valores) + ")"
    : c.modelo + ".message_post(" + JSON.stringify(c.ids) + ", body=" + JSON.stringify(c.body) + ", subtype_xmlid=" + JSON.stringify(c.subtype_xmlid) + ")";
  const enOdoo = ev => {
    if (!ev.odoo.length) return '<div class="meta">No escribe nada en Odoo.</div>';
    const detalle = "<pre>" + ev.odoo.map(c => esc(llamada(c))).join("\n") + "</pre>";
    if (ev.odoo_estado === "ok") return '<div class="meta ok-odoo">✓ Guardado en Odoo ' + esc(hace(ev.odoo_en)) + "</div>" + detalle;
    if (ev.odoo_estado === "pendiente") return '<div class="meta">Esperando para guardarse en Odoo' +
      (ev.odoo_error ? " · último intento: " + esc(ev.odoo_error) : "") + "</div>" + detalle;
    if (ev.odoo_estado === "error") return '<div class="alerta">Odoo no lo aceptó: ' + esc(ev.odoo_error || "") + "</div>" + detalle;
    return '<div class="meta">No se mandó a Odoo: el programa todavía no escribía.</div>' + detalle;
  };
  const cabecera = {
    escribe: "El programa escribe en Odoo: el campo «Depósito» de la orden de entrega, la estrella si es urgente " +
      "y una nota interna con quién hizo qué. Nunca valida entregas ni toca stock: eso sigue siendo de la oficina.",
    falta_campo: "Falta el campo «Depósito» en las órdenes de entrega de Odoo: hasta que exista, el programa solo lee.",
    solo_lectura: "Modo prueba: el programa solo lee Odoo (DEPOSITO_ESCRIBIR_ODOO=0). Abajo se ve lo que escribiría.",
    verificando: "Revisando si el campo «Depósito» existe en Odoo…",
  }[o.modo] || "";
  abrirModal(
    "<h2>Historial y Odoo</h2>" + '<div class="sub">' + esc(cabecera) + "</div>" +
    (o.errores ? '<div class="caja-alerta">' + (o.errores === 1 ? "Un cambio no se pudo" : o.errores + " cambios no se pudieron") +
      " guardar en Odoo. Si ya se arregló lo que decía el error, tocá «Reintentar».<br>" +
      '<button type="button" class="btn btn-azul btn-chico" id="reintentar-odoo" style="margin-top:10px">Reintentar</button></div>' : "") +
    (eventos.length ? eventos.map(ev =>
      '<div class="evento"><strong>' + esc(nombres[ev.accion] || ev.accion) + "</strong> · " + esc(de(ev)) + " · " + esc(ev.por || "") + " · " + esc(hace(ev.en)) +
      enOdoo(ev) + "</div>").join("")
      : '<p class="meta">Todavía no pasó nada.</p>') +
    '<div class="pie-modal"><button type="button" class="btn btn-gris" data-cerrar>Cerrar</button></div>', true);
  const reintentar = $("#reintentar-odoo");
  if (reintentar) reintentar.onclick = async () => {
    reintentar.disabled = true;
    try {
      const r = await api("/api/odoo/reintentar", {});
      avisar(r.reintentados === 1 ? "Un cambio volvió a la cola de Odoo" : r.reintentados + " cambios volvieron a la cola de Odoo");
    } catch (e) { avisar(e.message, { error: true }); }
    cerrarModal();
    refrescar();
  };
}

// ------------------------------------------------------------------ la hoja

// Cómo se imprime la hoja desde esta pantalla:
// - «directo»: la PC del depósito, con impresora. La manda a su impresora, sin ventanas.
// - «ambos»: otra PC (la de la oficina), y el depósito tiene impresora. «Imprimir en esta PC» abre
//   la ventana de imprimir de Windows, donde se elige la impresora (Edge recuerda la última);
//   «Imprimir en el depósito» la manda a la impresora del depósito, como si la tocaran allá.
// - «aca»: nadie imprime directo. Solo la ventana de imprimir del navegador.
function comoImprimir() {
  if (estado && estado.impresion) return "directo";
  return estado && estado.impresora ? "ambos" : "aca";
}

function botonesDelVisor(id) {
  const modo = comoImprimir();
  const aca = $("#visor-imprimir-aca");
  const deposito = $("#visor-imprimir");
  aca.hidden = modo === "directo";
  aca.textContent = modo === "ambos" ? "🖨 Imprimir en esta PC" : "🖨 Imprimir";
  deposito.hidden = modo === "aca";
  deposito.textContent = modo === "ambos" ? "🖨 Imprimir en el depósito" : "🖨 Imprimir";
  deposito.dataset.id = id;
  $("#visor-ayuda").hidden = modo === "directo";
}

function abrirHoja(id) {
  const p = buscar(id);
  $("#visor-titulo").textContent = "Hoja del pedido " + (p ? p.pedido : "");
  $("#visor-marco").dataset.cargada = "";
  $("#visor-marco").src = "/pdf/" + id;
  $("#visor-aparte").href = "/pdf/" + id;
  botonesDelVisor(id);
  $("#visor").hidden = false;
}

function cerrarVisor() {
  $("#visor").hidden = true;
  $("#visor-marco").src = "about:blank";
}

// La ventana de imprimir de Windows (la del navegador) con la hoja que se está viendo. No
// depende del ícono de imprimir del visor de PDF, que en la ventana del programa queda
// adentro de la hoja y es fácil de no ver.
function imprimirAca() {
  const marco = $("#visor-marco");
  const imprimir = () => {
    try {
      marco.contentWindow.focus();
      marco.contentWindow.print();
    } catch (e) {
      // Si el navegador no lo deja, la hoja se abre aparte: ahí se imprime con Ctrl+P.
      window.open(marco.src, "_blank");
    }
  };
  if (marco.dataset.cargada) return imprimir();
  marco.addEventListener("load", imprimir, { once: true });  // todavía está cargando la hoja
}

async function imprimirHoja(id, boton) {
  const p = buscar(id);
  if (boton) boton.disabled = true;
  try {
    const r = await api("/api/imprimir", { id });
    avisar("Mandé la hoja de " + (p ? p.pedido : "el pedido") + " a la impresora" +
      (estado && estado.local ? "" : " del depósito") + " (" + r.impresora + ")");
  } catch (e) {
    avisar(e.message, { error: true, duracion: 9000 });
  }
  // Un rato bloqueado: que un doble toque no imprima dos hojas.
  if (boton) setTimeout(() => { boton.disabled = false; }, 3000);
}

async function accion(tipo, id, por, mensaje) {
  try {
    await api("/api/" + tipo, { id, por: por || quienSoy() });
    if (mensaje) avisar(mensaje);
  } catch (e) { avisar(e.message, { error: true }); }
  refrescar();
}

async function tildar(renglon) {
  const marcado = !renglon.classList.contains("tildado");
  renglon.classList.toggle("tildado", marcado);
  renglon.setAttribute("aria-checked", marcado);
  $(".tilde", renglon).textContent = marcado ? "✓" : "";
  try {
    await api("/api/tilde", { id: Number(renglon.dataset.pedido), move_id: Number(renglon.dataset.move), marcado });
  } catch (e) { avisar(e.message, { error: true }); }
}

// ------------------------------------------------------------------ eventos

document.addEventListener("click", e => {
  const t = e.target;
  const pest = t.closest("[data-pestana]");
  if (pest) {
    pestana = pest.dataset.pestana; guardar("pestana_" + MODO, pestana);
    pintar(); window.scrollTo(0, 0); return;
  }
  if (t.closest("#visor-cerrar")) { cerrarVisor(); return; }
  if (t.closest("#activar-sonido")) { destrabarAudio(); sonar(); return; }
  const conexion = t.closest("[data-conexion]");
  if (conexion) { responderConexion(conexion); return; }
  if (t.closest("[data-ver-historial]")) { e.preventDefault(); abrirDiagnostico(); return; }
  if (t.closest("[data-cerrar]")) { cerrarModal(); return; }
  if (t.id === "modal") { cerrarModal(); return; }
  const renglon = t.closest(".renglon[data-move]");
  if (renglon && MODO === "deposito") { tildar(renglon); return; }
  const boton = t.closest("[data-accion]");
  if (boton) {
    const id = Number(boton.dataset.id);
    const tipo = boton.dataset.accion;
    if (tipo === "hoja") return abrirHoja(id);
    if (tipo === "imprimir") return imprimirHoja(id, boton);
    if (tipo === "imprimir-aca") return imprimirAca();
    if (tipo === "listo") return abrirListo(id);
    if (tipo === "enviar") return abrirEnviar(id);
    if (tipo === "quitar") {
      const p = buscar(id);
      if (!confirm("¿Sacar " + (p ? p.pedido : "el pedido") + " de la lista del depósito?")) return;
      return accion("quitar", id, null, (p ? p.pedido : "El pedido") + " volvió a «Para enviar»");
    }
    if (tipo === "deshacer") return accion("deshacer", id, null, "Volvió a «Para preparar»");
    if (tipo === "salio") return marcarSalio(id);
    if (tipo === "salio-directo") return abrirSalioDirecto(id);
    if (tipo === "no-salio") {
      const p = buscar(id);
      return accion("no-salio", id, null, p && !p.hecho ? "Volvió a «Para enviar»" : "Volvió a preparados");
    }
    if (tipo === "fecha") return abrirFecha(id);
    if (tipo === "visto") return accion("visto", id, null);
    if (tipo === "archivar") return accion("archivar", id, null, "Listo, lo saqué de la lista");
    return;
  }
  if (t.closest("a, button")) return;
  const tarjeta = t.closest("[data-abrir]");
  if (tarjeta) abrirDetalle(Number(tarjeta.dataset.abrir));
});

document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  if (!$("#visor").hidden) cerrarVisor();
  else if (!$("#modal").hidden) cerrarModal();
});
document.addEventListener("pointerdown", () => { if (!audio || audio.state !== "running") destrabarAudio(); });
$("#estado-sync").addEventListener("click", sincronizarAhora);
// Cuándo terminó de cargar la hoja en el visor: «Imprimir en esta PC» espera a que esté.
$("#visor-marco").addEventListener("load", e => {
  e.target.dataset.cargada = e.target.src.indexOf("/pdf/") >= 0 ? "1" : "";
});
$("#ver-diagnostico").addEventListener("click", e => { e.preventDefault(); abrirDiagnostico(); });
$("#ver-ajustes").addEventListener("click", e => { e.preventDefault(); abrirAjustes(); });

refrescar();
setInterval(refrescar, 5000);
