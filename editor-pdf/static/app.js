"use strict";
const $ = s => document.querySelector(s);
const visor = $("#visor"), hojas = $("#hojas"), panel = $("#panel");

function h(tag, props = {}, ...hijos) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "style") Object.assign(e.style, v);
    else if (k === "value" || k === "checked" || k === "disabled") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...hijos.flat().filter(x => x != null && x !== false));
  return e;
}

const E = {
  docs: [], act: null, capacidades: { office: false, ocr: [] }, modo: "seleccion", zoom: 1, solapa: "paginas",
  contenido: new Map(), elegidas: new Set(), sel: null, activo: null, hallazgos: [], manejadores: new Map(), extra: {},
};
const pref = Object.assign({
  color: "#d0312d", marca: "#ffd84d", grosor: 2, tam: 12, familia: "sans", tinta: "#000000", negrita: false, cursiva: false,
  relleno: false, opacidad: 1, sello: "APROBADO", autor: "", parrafo: false, escala: 1, tipocampo: "texto",
}, JSON.parse(localStorage.getItem("editor-pdf") || "{}"));
const guardarPref = () => localStorage.setItem("editor-pdf", JSON.stringify(pref));
const doc = () => E.docs.find(d => d.id === E.act);

// ------------------------------------------------------------ servidor
function aviso(texto, error = false) {
  const a = h("div", { class: "aviso" + (error ? " error" : "") }, texto);
  $("#avisos").append(a);
  setTimeout(() => a.remove(), error ? 8000 : 4500);
}

class ErrorServidor extends Error {}
async function pedir(ruta, cuerpo, cabeceras = {}) {
  let r;
  try {
    r = await fetch("/api/" + ruta, cuerpo === undefined ? {} : {
      method: "POST", headers: { "content-type": "application/json", "x-editor-pdf": "1", ...cabeceras }, body: JSON.stringify(cuerpo),
    });
  } catch { throw new ErrorServidor("El editor no responde. Compruebe que el programa siga abierto."); }
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new ErrorServidor(d.error || (Array.isArray(d.detail) ? "Datos incompletos o no válidos." : `Error ${r.status}`));
  }
  return r;
}

// Mientras hay una operación en curso se ignoran otras órdenes, porque la pantalla está
// desactualizada. Los campos de formulario sí hacen cola: se identifican por nombre y área.
let ocupados = 0, cola = Promise.resolve();
async function trabajar(f, encolar = false) {
  if (ocupados && !encolar) return;
  ocupados++;
  const turno = cola;
  let soltar;
  cola = new Promise(ok => { soltar = ok; });
  await turno;
  const t = setTimeout(() => { $("#ocupado").hidden = false; }, 250);
  try { return await f(); }
  catch (e) {
    aviso(e.message, true);
    if (!(e instanceof ErrorServidor)) console.error(e);
  } finally { ocupados--; soltar(); clearTimeout(t); $("#ocupado").hidden = true; }
}

async function mutar(ruta, cuerpo) {
  let r;
  try { r = await pedir(ruta, cuerpo); }
  catch (e) {
    if (e.message !== "FIRMADO") throw e;
    $("#ocupado").hidden = true;
    const ok = await dialogo("Este documento está firmado", [], {
      nota: "Cualquier cambio invalida las firmas digitales que contiene. Puede deshacerlo mientras no cierre el documento.", accion: "Modificar de todos modos",
    });
    if (!ok) return null;
    r = await pedir(ruta, cuerpo, { "x-forzar": "1" });
  }
  const d = await r.json();
  recibir(d.info);
  if (d.mensaje) aviso(d.mensaje);
  return d;
}
const op = (nombre, args = {}, encolar = false) => { const id = E.act; return trabajar(() => mutar(`doc/${id}/op/${nombre}`, args), encolar); };

const leer = archivo => new Promise((ok, mal) => {
  const l = new FileReader();
  l.onload = () => ok(l.result);
  l.onerror = () => mal(new ErrorServidor(`No se pudo leer ${archivo.name}.`));
  l.readAsDataURL(archivo);
});

function elegir(acepta = "", multiple = false) {
  return new Promise(ok => {
    const i = h("input", { type: "file", accept: acepta, multiple });
    i.onchange = () => ok([...i.files]);
    i.oncancel = () => ok([]);
    i.click();
  });
}

async function bajar(blob, nombre) {
  if (E.capacidades.escritorio) {
    const r = await (await pedir("escritorio/exportado", { nombre, archivo: await leer(blob) })).json();
    if (r.mensaje) aviso(r.mensaje);
    return;
  }
  const a = h("a", { href: URL.createObjectURL(blob), download: nombre });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
async function bajarRespuesta(r) {
  const m = /filename\*=UTF-8''([^;]+)/.exec(r.headers.get("content-disposition") || "");
  await bajar(await r.blob(), m ? decodeURIComponent(m[1]) : "archivo");
}

// ------------------------------------------------------------ diálogos
// campos: {id, etiqueta, tipo, valor, opciones, acepta, multiple, nodo}
function dialogo(titulo, campos, { nota, accion = "Aceptar", cuerpo, soloCerrar } = {}) {
  return new Promise(ok => {
    const nodos = {};
    const filas = campos.map(c => {
      if (c.nodo) return c.nodo;
      const base = { id: "d-" + c.id, name: c.id };
      let e;
      if (c.tipo === "select") e = h("select", base, c.opciones.map(([v, t]) => h("option", { value: v }, t)));
      else if (c.tipo === "area") e = h("textarea", base);
      else if (c.tipo === "check") e = h("input", { ...base, type: "checkbox" });
      else e = h("input", { ...base, type: { archivo: "file", clave: "password", numero: "number", color: "color" }[c.tipo] || "text", accept: c.acepta, multiple: c.multiple, step: c.paso, min: c.min, max: c.max, placeholder: c.ejemplo, autocomplete: c.tipo === "clave" ? "new-password" : "off" });
      if (c.tipo === "check") e.checked = !!c.valor;
      else if (c.tipo !== "archivo" && c.valor != null) e.value = c.valor;
      nodos[c.id] = [c, e];
      return c.tipo === "check" ? h("label", { class: "linea" }, e, c.etiqueta) : h("label", {}, c.etiqueta, e);
    });
    let salida = null;
    const d = h("dialog", { "aria-label": titulo }, h("form", {
      onsubmit: ev => {
        ev.preventDefault();
        salida = {};
        for (const [id, [c, e]] of Object.entries(nodos))
          salida[id] = c.tipo === "check" ? e.checked : c.tipo === "archivo" ? [...e.files] : c.tipo === "numero" ? Number(e.value) : e.value;
        d.close();
      },
    }, h("h2", {}, titulo), nota && h("p", {}, nota), filas, cuerpo && h("div", { class: "cuerpo" }, cuerpo),
    h("div", { class: "acciones" },
      h("button", { type: "button", onclick: () => d.close() }, soloCerrar ? "Cerrar" : "Cancelar"),
      !soloCerrar && h("button", { class: "principal" }, accion))));
    d.addEventListener("close", () => { d.remove(); ok(salida); });
    document.body.append(d);
    d.showModal();
  });
}

function rango(texto) {
  const total = doc().paginas.length, out = new Set();
  if (!texto.trim()) return null;
  for (const p of texto.split(",")) {
    const m = /^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$/.exec(p);
    const a = m && +m[1], b = m && +(m[2] || m[1]);
    if (!m || a < 1 || b > total || a > b) throw new ErrorServidor(`Rango no válido: «${p.trim()}». Use, por ejemplo, 1-3,5 (hay ${total} páginas).`);
    for (let n = a; n <= b; n++) out.add(n - 1);
  }
  return [...out].sort((a, b) => a - b);
}
function textoRango(ps) {
  const out = [];
  for (const n of ps) { const u = out.at(-1); if (u && u[1] === n - 1) u[1] = n; else out.push([n, n]); }
  return out.map(([a, b]) => a === b ? a + 1 : `${a + 1}-${b + 1}`).join(",");
}
const elegidasOrden = () => [...E.elegidas].sort((a, b) => a - b);
const campoPaginas = () => ({ id: "paginas", etiqueta: "Páginas (vacío = todas)", ejemplo: "1-3,5", valor: textoRango(elegidasOrden()) });

// Diálogo que termina en una operación; conserva los errores de rango dentro de trabajar().
async function formOp(titulo, campos, opciones, f) {
  const v = await dialogo(titulo, campos, opciones);
  if (v) return trabajar(async () => {
    if ("paginas" in v) v.paginas = rango(v.paginas);
    return f(v);
  });
}
const mut = (nombre, args) => mutar(`doc/${E.act}/op/${nombre}`, args);

// ------------------------------------------------------------ documentos
async function abrirArchivo(f, manejador) {
  const info = await abrirCon("abrir", { nombre: f.name, archivo: await leer(f) }, f.name);
  if (info && manejador && /\.pdf$/i.test(f.name)) E.manejadores.set(info.id, manejador);
}

// Abre pidiendo la contraseña las veces que haga falta. Devuelve null si el usuario desiste.
async function abrirCon(ruta, cuerpo, nombre) {
  for (;;) {
    try {
      const info = await (await pedir(ruta, cuerpo)).json();
      recibir(info, true);
      if (info.solo_lectura) aviso("El autor restringió la edición: se abre en modo de lectura.");
      if (info.aviso) aviso(info.aviso, true);
      return info;
    } catch (e) {
      if (!e.message.startsWith("CLAVE")) throw e;
      $("#ocupado").hidden = true;
      const v = await dialogo("Documento protegido", [{ id: "clave", etiqueta: "Contraseña", tipo: "clave" }],
        { nota: (e.message === "CLAVE_MAL" ? "La contraseña no es correcta. " : "") + `Escriba la contraseña de ${nombre}.`, accion: "Abrir" });
      if (!v) return null;
      cuerpo.clave = v.clave;
    }
  }
}

// Versión de escritorio: archivos elegidos en el diálogo de Windows o desde el Explorador.
async function abrirPendientes(lista) {
  for (const p of lista) {
    try { if (!await abrirCon("escritorio/pendiente", { id: p.id }, p.nombre)) await pedir("escritorio/descartar", { id: p.id }); }
    catch (e) { aviso(e.message, true); }
  }
}
function novedades() {
  trabajar(async () => abrirPendientes(await (await pedir("escritorio/pendientes")).json()), true);
}

async function abrir() {
  if (E.capacidades.escritorio) return trabajar(async () => abrirPendientes(await (await pedir("escritorio/abrir", {})).json()));
  let entradas;
  if (window.showOpenFilePicker) {
    try { entradas = await Promise.all((await showOpenFilePicker({ multiple: true })).map(async m => [await m.getFile(), m])); }
    catch { return; }
  } else entradas = (await elegir("", true)).map(f => [f]);
  await trabajar(async () => { for (const [f, m] of entradas) await abrirArchivo(f, m); });
}

async function guardar(como) {
  const d = doc();
  if (E.capacidades.escritorio) return trabajar(async () => {
    const r = await (await pedir(`escritorio/guardar/${d.id}`, { como })).json();
    if (r.info) { recibir(r.info); aviso(r.mensaje); }
  });
  let m = como ? null : E.manejadores.get(d.id);
  if (window.showSaveFilePicker && !m) {
    try { m = await showSaveFilePicker({ suggestedName: d.nombre + ".pdf", types: [{ description: "PDF", accept: { "application/pdf": [".pdf"] } }] }); }
    catch { return; }
  }
  await trabajar(async () => {
    const r = await pedir(`doc/${d.id}/guardar`, {}), blob = await r.blob();
    if (m) {
      const w = await m.createWritable();
      await w.write(blob);
      await w.close();
      E.manejadores.set(d.id, m);
      aviso(`Guardado en ${m.name}.`);
    } else bajar(blob, d.nombre + ".pdf");
    recibir(await (await pedir(`doc/${d.id}/guardado`, { version: +r.headers.get("x-version") })).json());
  });
}

async function cerrar(id) {
  const d = E.docs.find(x => x.id === id);
  if (d.sin_guardar && !await dialogo(`¿Cerrar ${d.nombre}?`, [], { nota: "Tiene cambios sin guardar que se perderán.", accion: "Cerrar sin guardar" })) return;
  await trabajar(async () => {
    await pedir(`doc/${id}/cerrar`, {});
    E.docs = E.docs.filter(x => x.id !== id);
    E.manejadores.delete(id);
    if (E.act === id) activar(E.docs.at(-1)?.id ?? null);
    pintarPestanas();
  });
}

function recibir(info, activarlo = false) {
  const i = E.docs.findIndex(d => d.id === info.id);
  const previo = E.docs[i];
  if (i < 0) E.docs.push(info); else E.docs[i] = info;
  if (activarlo || i < 0) return activar(info.id);
  if (info.id !== E.act) return pintarPestanas();
  if (previo.version !== info.version) {
    E.contenido.clear(); E.sel = E.activo = null; E.hallazgos = []; $("#flotante").hidden = true;
    const total = info.paginas.length;
    E.elegidas = new Set([...E.elegidas].filter(n => n < total));
    if (JSON.stringify(previo.paginas) !== JSON.stringify(info.paginas)) armarHojas(true);
    else refrescarHojas();
    pintarPanel();
  }
  pintarPestanas();
}

function activar(id) {
  E.act = id;
  E.contenido.clear(); E.elegidas.clear(); E.sel = E.activo = null; E.hallazgos = [];
  $("#flotante").hidden = true;
  if (id) zoomAncho(false);
  armarHojas();
  visor.scrollTop = 0;
  modo("seleccion");
  pintarPestanas(); pintarPanel();
}

function pintarPestanas() {
  const d = doc();
  $("#pestanas").replaceChildren(...E.docs.map(x => h("div", { class: "pestana", role: "tab", "aria-selected": String(x.id === E.act) },
    h("button", { class: "nombre", title: x.nombre, onclick: () => x.id !== E.act && activar(x.id) }, (x.sin_guardar ? "● " : "") + x.nombre),
    h("button", { class: "x", "aria-label": `Cerrar ${x.nombre}`, onclick: () => cerrar(x.id) }, "✕"))));
  document.querySelectorAll("[data-doc]").forEach(b => { b.disabled = !d; });
  $("#b-deshacer").disabled = !d?.deshacer;
  $("#b-rehacer").disabled = !d?.rehacer;
  $("#inicio").hidden = !!d;
  $("#n-total").textContent = d ? "de " + d.paginas.length : "";
  $("#b-zoom").textContent = Math.round(E.zoom * 100) + " %";
  document.title = d ? `${d.nombre} · Editor PDF` : "Editor PDF";
  if (!d) $("#n-pagina").value = "";
}

// ------------------------------------------------------------ hojas
const PT = 96 / 72;
const escala = () => E.zoom * PT;
const observador = new IntersectionObserver(es => es.forEach(e => {
  e.target.visible = e.isIntersecting;
  if (e.isIntersecting) cargarHoja(e.target);
}), { root: visor, rootMargin: "500px" });

function armarHojas(conservar = false) {
  const n = conservar ? paginaActual() : 0;
  observador.disconnect();
  const d = doc();
  hojas.replaceChildren(...(d ? d.paginas.map(([w, a], i) => {
    const e = h("div", { class: "hoja", "data-n": i }, h("img", { alt: "", draggable: "false" }), h("div", { class: "capa" }));
    e.style.width = w * escala() + "px"; e.style.height = a * escala() + "px";
    observador.observe(e);
    return e;
  }) : []));
  if (conservar) hojas.children[Math.min(n, d.paginas.length - 1)]?.scrollIntoView({ block: "start" });
  paginaVisible();
}
// No se redibuja la capa donde el usuario está escribiendo.
const enUso = e => e.querySelector(".editor,.campo:focus");
function refrescarHojas() { for (const e of hojas.children) { if (!enUso(e)) e.lastChild.replaceChildren(); if (e.visible) cargarHoja(e); } }

function cargarHoja(e) {
  const d = doc(), n = +e.dataset.n;
  if (!d) return;
  const z = Math.round(escala() * (window.devicePixelRatio || 1) * 100) / 100;
  const src = `/api/doc/${d.id}/pagina/${n}?z=${z}&v=${d.version}`;
  const img = e.firstChild;
  if (img.getAttribute("src") !== src) img.src = src;
  contenido(n).then(() => capa(n)).catch(x => aviso(x.message, true));
}
function contenido(n) {
  const d = doc(), clave = `${d.id}/${d.version}/${n}`;
  if (!E.contenido.has(clave)) {
    const p = pedir(`doc/${d.id}/contenido/${n}`).then(r => r.json()).then(c => { p.listo = c; return c; });
    p.catch(() => E.contenido.delete(clave));
    E.contenido.set(clave, p);
  }
  return E.contenido.get(clave);
}
const listo = n => { const d = doc(); return E.contenido.get(`${d.id}/${d.version}/${n}`)?.listo; };
const caja = ([x0, y0, x1, y1]) => { const k = escala(); return { left: x0 * k + "px", top: y0 * k + "px", width: (x1 - x0) * k + "px", height: (y1 - y0) * k + "px" }; };

function paginaActual() {
  const m = visor.scrollTop + visor.clientHeight * .35;
  let n = 0;
  for (const e of hojas.children) { if (e.offsetTop > m) break; n = +e.dataset.n; }
  return n;
}
function paginaVisible() { if (doc() && document.activeElement !== $("#n-pagina")) $("#n-pagina").value = paginaActual() + 1; }
visor.addEventListener("scroll", () => { paginaVisible(); $("#flotante").hidden = true; });
function irA(n, bbox) {
  const e = hojas.children[n];
  if (e) visor.scrollTo({ top: e.offsetTop - (bbox ? visor.clientHeight / 3 - bbox[1] * escala() : 10), behavior: "auto" });
}

function zoom(z, rearmar = true) {
  const n = paginaActual(), e = hojas.children[n];
  const f = e ? (visor.scrollTop - e.offsetTop) / e.offsetHeight : 0;
  E.zoom = Math.min(5, Math.max(.15, z));
  $("#b-zoom").textContent = Math.round(E.zoom * 100) + " %";
  if (!rearmar || !doc()) return;
  doc().paginas.forEach(([w, a], i) => {
    const x = hojas.children[i];
    x.style.width = w * escala() + "px"; x.style.height = a * escala() + "px";
  });
  if (e) visor.scrollTop = e.offsetTop + f * e.offsetHeight;
  clearTimeout(zoom.t);
  zoom.t = setTimeout(refrescarHojas, 120);
}
function zoomAncho(rearmar = true) {
  const w = Math.max(...doc().paginas.map(p => p[0]));
  zoom(Math.min((visor.clientWidth - 60) / (w * PT), rearmar ? 5 : 1.5), rearmar);
}

// ------------------------------------------------------------ capa interactiva
function capa(n) {
  const e = hojas.children[n], c = doc() && listo(n);
  if (!e || !c) return;
  const k = e.lastChild, m = E.modo, out = [], d = doc();
  if (enUso(e)) return;
  if (m === "editar") {
    const grupos = pref.parrafo ? Object.values(Object.groupBy(c.objetos.filter(o => o.tipo === "linea"), o => "b" + o.bloque)) : c.objetos.filter(o => o.tipo === "linea").map(o => [o]);
    c.objetos.filter(o => o.tipo === "imagen").forEach(o => out.push(objeto(n, { tipo: "imagen", bbox: o.bbox, indice: o.indice })));
    grupos.forEach(g => out.push(objeto(n, {
      tipo: "texto", lineas: g, bbox: [Math.min(...g.map(o => o.bbox[0])), Math.min(...g.map(o => o.bbox[1])), Math.max(...g.map(o => o.bbox[2])), Math.max(...g.map(o => o.bbox[3]))],
    })));
  } else {
    if (m === "seleccion" || m === "enlace") c.enlaces.forEach(l => out.push(h("div", {
      class: "enlace", style: caja(l.bbox), title: l.uri || (l.destino >= 0 ? `Ir a la página ${l.destino + 1}` : ""),
      onpointerdown: ev => ev.stopPropagation(),
      onclick: async () => {
        if (m === "enlace") { if (await dialogo("¿Quitar este enlace?", [], { nota: l.uri || "", accion: "Quitar" })) op("borrar_enlace", { pagina_n: n, area: l.bbox }); }
        else if (l.uri) { if (/^(https?:|mailto:|tel:)/i.test(l.uri)) abrirEnlace(l.uri); }
        else if (l.destino >= 0) irA(l.destino);
      },
    })));
    if (m === "seleccion") c.comentarios.forEach(a => out.push(notaCapa(n, a)));
    if (m === "seleccion" || m === "crearcampo") c.campos.forEach(f => out.push(campoCapa(n, f)));
    if (E.sel) out.push(...rectsSel(n).map(r => h("div", { class: "sel", style: caja(r) })));
  }
  E.hallazgos.filter(x => x.pagina === n).forEach(x => out.push(h("div", { class: "hallazgo", style: caja(x.bbox) })));
  if (d.id === E.act) k.replaceChildren(...out.filter(Boolean));
}
const capas = () => { for (const e of hojas.children) if (e.visible) capa(+e.dataset.n); };

function arrastrar(ev, mover, soltar) {
  ev.preventDefault(); ev.stopPropagation();
  if (ocupados) return;
  const x = ev.clientX, y = ev.clientY, k = escala();
  let movio = false;
  const m = e => { const dx = (e.clientX - x) / k, dy = (e.clientY - y) / k; if (Math.hypot(dx, dy) * k > 3) movio = true; if (movio) mover(dx, dy); };
  const f = e => {
    removeEventListener("pointermove", m); removeEventListener("pointerup", f); removeEventListener("pointercancel", f);
    soltar(movio, (e.clientX - x) / k, (e.clientY - y) / k);
  };
  addEventListener("pointermove", m); addEventListener("pointerup", f); addEventListener("pointercancel", f);
}

function objeto(n, o) {
  const el = h("div", { class: "obj", style: caja(o.bbox), title: o.tipo === "texto" ? "Clic para editar; arrastre para mover" : "Arrastre para mover; use la esquina para cambiar el tamaño" });
  el.addEventListener("pointerdown", ev => {
    if (ev.button || ev.target.className === "tirador") return;
    arrastrar(ev, (dx, dy) => { el.style.translate = `${dx * escala()}px ${dy * escala()}px`; }, (movio, dx, dy) => {
      if (!movio) return seleccionarObjeto(n, o, el);
      if (o.tipo === "texto") op("editar_texto", { pagina_n: n, lineas_bbox: o.lineas.map(l => l.bbox), texto: o.lineas.map(l => l.texto).join("\n"), dx, dy });
      else op("mover_imagen", { pagina_n: n, indice: o.indice, destino: [o.bbox[0] + dx, o.bbox[1] + dy, o.bbox[2] + dx, o.bbox[3] + dy] });
    });
  });
  if (o.tipo === "imagen") el.append(h("div", {
    class: "tirador", onpointerdown: ev => {
      const w = o.bbox[2] - o.bbox[0], a = o.bbox[3] - o.bbox[1];
      const nuevo = (dx, dy) => { const f = Math.max(.05, (w + dx) / w, (a + dy) / a); return [o.bbox[0], o.bbox[1], o.bbox[0] + w * f, o.bbox[1] + a * f]; };
      arrastrar(ev, (dx, dy) => Object.assign(el.style, caja(nuevo(dx, dy))), (mv, dx, dy) => mv && op("mover_imagen", { pagina_n: n, indice: o.indice, destino: nuevo(dx, dy) }));
    },
  }));
  return el;
}
function seleccionarObjeto(n, o, el) {
  document.querySelectorAll(".obj.activo").forEach(x => x.classList.remove("activo"));
  el.classList.add("activo");
  E.activo = { clase: "objeto", n, ...o };
  if (o.tipo === "texto") editorTexto(n, o);
  pintarOpciones();
}

function editorTexto(n, o) {
  const l = o.lineas[0], original = o.lineas.map(x => x.texto).join("\n");
  Object.assign(pref, { tam: l.tam, tinta: l.color, familia: l.familia, negrita: l.negrita, cursiva: l.cursiva });
  const t = h("textarea", { class: "editor", rows: o.lineas.length, spellcheck: "false", "aria-label": "Texto", value: original });
  const estilo = () => Object.assign(t.style, {
    fontSize: pref.tam * escala() + "px", color: pref.tinta, fontWeight: pref.negrita ? 700 : 400, fontStyle: pref.cursiva ? "italic" : "normal",
    fontFamily: { sans: "Arial,Helvetica,sans-serif", serif: "'Times New Roman',Times,serif", mono: "'Courier New',monospace" }[pref.familia],
  });
  const p = caja(o.bbox);
  Object.assign(t.style, { left: `calc(${p.left} - 4px)`, top: `calc(${p.top} - 2px)`, width: `calc(${p.width} + 60px)`, height: `calc(${p.height} + 10px)` });
  estilo();
  let hecho = false;
  const fin = aplicar => {
    if (hecho) return;
    hecho = true;
    removeEventListener("pointerdown", fuera, true);
    t.remove(); E.editor = null;
    const cambios = {};
    if (pref.tam !== l.tam) cambios.tam = pref.tam;
    if (pref.tinta !== l.color) cambios.color_texto = pref.tinta;
    for (const c of ["familia", "negrita", "cursiva"]) if (pref[c] !== l[c]) cambios[c] = pref[c];
    if (aplicar && (t.value !== original || Object.keys(cambios).length))
      op("editar_texto", { pagina_n: n, lineas_bbox: o.lineas.map(x => x.bbox), texto: t.value, ...cambios });
    else { E.activo = null; capa(n); pintarOpciones(); }
  };
  const fuera = ev => { if (ev.target !== t && !$("#opciones").contains(ev.target)) { ev.stopPropagation(); fin(true); } };
  t.onkeydown = ev => {
    ev.stopPropagation();
    if (ev.key === "Escape") fin(false);
    if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); fin(true); }
  };
  E.editor = { estilo, fin };
  hojas.children[n].lastChild.append(t);
  setTimeout(() => { t.focus(); addEventListener("pointerdown", fuera, true); });
}

const abrirEnlace = uri => E.capacidades.escritorio ? trabajar(() => pedir("escritorio/enlace", { uri })) : window.open(uri, "_blank", "noopener");
const NOMBRE_NOTA = { Highlight: "Resaltado", Underline: "Subrayado", StrikeOut: "Tachado", Squiggly: "Subrayado ondulado", Text: "Nota", FreeText: "Cuadro de texto", Ink: "Dibujo", Line: "Línea", Square: "Rectángulo", Circle: "Elipse", Stamp: "Sello", Redact: "Marca de censura", Polygon: "Polígono", PolyLine: "Polilínea", FileAttachment: "Archivo adjunto" };
const esMarca = t => ["Highlight", "Underline", "StrikeOut", "Squiggly", "Redact"].includes(t);
function notaCapa(n, a) {
  const activo = E.activo?.clase === "nota" && E.activo.xref === a.xref && E.activo.n === n;
  const el = h("div", { class: "nota" + (activo ? " activo" : ""), style: caja(a.bbox), title: `${NOMBRE_NOTA[a.tipo] || a.tipo}${a.contenido ? ": " + a.contenido : ""}` });
  el.addEventListener("pointerdown", ev => {
    if (ev.button || (esMarca(a.tipo) && !ev.altKey && a.tipo !== "Redact" && ev.detail > 1)) return;
    arrastrar(ev, (dx, dy) => { if (!esMarca(a.tipo)) el.style.translate = `${dx * escala()}px ${dy * escala()}px`; }, (movio, dx, dy) => {
      if (movio && !esMarca(a.tipo)) return op("editar_comentario", { pagina_n: n, xref: a.xref, dx, dy });
      E.activo = { clase: "nota", n, xref: a.xref };
      E.solapa = "comentarios";
      capas(); pintarPanel();
    });
  });
  return el;
}

function campoCapa(n, f) {
  const enviar = valor => op("llenar_campo", { pagina_n: n, nombre: f.nombre, area: f.bbox, valor }, true);
  const bloqueo = f.solo_lectura || doc().solo_lectura;
  const base = { class: "campo", style: { ...caja(f.bbox), fontSize: Math.min((f.bbox[3] - f.bbox[1]) * escala() * (f.multilinea ? .3 : .62), 12 * escala()) + "px" }, title: f.nombre, "aria-label": f.nombre, disabled: bloqueo, onpointerdown: ev => ev.stopPropagation(), onkeydown: ev => ev.stopPropagation(), onblur: () => setTimeout(() => capa(n), 50) };
  if (E.modo === "crearcampo") return h("div", { ...base, class: "campo", style: { ...base.style, pointerEvents: "auto" }, onclick: async () => { if (await dialogo(`¿Eliminar el campo ${f.nombre}?`, [], { accion: "Eliminar" })) op("borrar_campo", { pagina_n: n, nombre: f.nombre, area: f.bbox }); } }, f.nombre);
  if (f.tipo === "Text") return f.multilinea ? h("textarea", { ...base, value: f.valor || "", onchange: ev => enviar(ev.target.value) }) : h("input", { ...base, value: f.valor || "", onchange: ev => enviar(ev.target.value) });
  if (f.tipo === "CheckBox" || f.tipo === "RadioButton") return h("button", { ...base, class: "campo check", role: f.tipo === "CheckBox" ? "checkbox" : "radio", "aria-checked": String(f.marcado), onclick: () => enviar(f.tipo === "RadioButton" ? true : !f.marcado) });
  if (f.tipo === "ComboBox" || f.tipo === "ListBox") {
    const ops = f.opciones.includes(f.valor) || !f.valor ? f.opciones : [f.valor, ...f.opciones];
    return h("select", { ...base, onchange: ev => enviar(ev.target.value) }, ops.map(o => h("option", { value: o, selected: o === f.valor }, o)));
  }
  return null;
}

// ------------------------------------------------------------ selección de texto
function palabraEn(n, p, exacta) {
  const ws = listo(n)?.palabras || [];
  let mejor = -1, dist = Infinity;
  ws.forEach((w, i) => {
    const dx = Math.max(w[0] - p[0], 0, p[0] - w[2]), dy = Math.max(w[1] - p[1], 0, p[1] - w[3]);
    const d = dx + dy * 4;
    if (d < dist) { dist = d; mejor = i; }
  });
  return exacta && dist > 40 ? -1 : mejor;
}
function rectsSel(n) {
  const s = E.sel;
  if (!s || s.n !== n) return [];
  const [a, b] = [Math.min(s.a, s.b), Math.max(s.a, s.b)], out = [];
  let clave = null;
  for (const w of listo(n).palabras.slice(a, b + 1)) {
    const k = w[5] + "/" + w[6];
    if (k === clave) { const u = out.at(-1); u[0] = Math.min(u[0], w[0]); u[1] = Math.min(u[1], w[1]); u[2] = Math.max(u[2], w[2]); u[3] = Math.max(u[3], w[3]); }
    else out.push(w.slice(0, 4));
    clave = k;
  }
  return out;
}
function textoSel() {
  const s = E.sel;
  if (!s) return "";
  let clave = null, t = "";
  for (const w of listo(s.n).palabras.slice(Math.min(s.a, s.b), Math.max(s.a, s.b) + 1)) {
    const k = w[5] + "/" + w[6];
    t += (clave === null ? "" : k === clave ? " " : "\n") + w[4];
    clave = k;
  }
  return t;
}
async function copiar() {
  try { await navigator.clipboard.writeText(textoSel()); aviso("Texto copiado."); }
  catch { aviso("El navegador no permitió copiar.", true); }
}
const marcarSel = tipo => op("marcar", { pagina_n: E.sel.n, tipo, rects: rectsSel(E.sel.n), color_marca: tipo === "resaltar" ? pref.marca : pref.color, contenido: "", autor: pref.autor });
function flotanteSel(x, y) {
  const f = $("#flotante");
  f.replaceChildren(h("button", { onclick: copiar }, "Copiar"), h("button", { onclick: () => marcarSel("resaltar") }, "Resaltar"), h("button", { onclick: () => marcarSel("subrayar") }, "Subrayar"), h("button", { onclick: () => marcarSel("tachar") }, "Tachar"),
    h("button", { onclick: () => op("marcar_censura", { pagina_n: E.sel.n, rects: rectsSel(E.sel.n) }) }, "Marcar censura"));
  f.hidden = false;
  f.style.left = Math.min(x, innerWidth - f.offsetWidth - 10) + "px";
  f.style.top = Math.min(y + 14, innerHeight - f.offsetHeight - 10) + "px";
}

// ------------------------------------------------------------ modos de dibujo
const MODOS = {
  seleccion: {}, editar: { titulo: "Editar texto e imágenes", ops: ["parrafo", "familia", "tam", "tinta", "negrita", "cursiva"], ayuda: "Clic en un texto para corregirlo. Intro aplica, Mayús+Intro agrega un renglón." },
  texto: { titulo: "Agregar texto", ops: ["familia", "tam", "tinta", "negrita", "cursiva"], ayuda: "Clic donde debe empezar el texto.", gesto: "punto" },
  imagen: { titulo: "Insertar imagen", ayuda: "Arrastre un recuadro para ubicarla.", gesto: "area" },
  marcaresaltar: { titulo: "Resaltar", ops: ["marca", "autor"], ayuda: "Arrastre sobre el texto.", gesto: "texto" },
  marcasubrayar: { titulo: "Subrayar", ops: ["color", "autor"], ayuda: "Arrastre sobre el texto.", gesto: "texto" },
  marcatachar: { titulo: "Tachar", ops: ["color", "autor"], ayuda: "Arrastre sobre el texto.", gesto: "texto" },
  marcaondulado: { titulo: "Subrayado ondulado", ops: ["color", "autor"], ayuda: "Arrastre sobre el texto.", gesto: "texto" },
  nota: { titulo: "Nota", ops: ["color", "autor"], ayuda: "Clic donde quiere dejar la nota.", gesto: "punto" },
  caja_texto: { titulo: "Cuadro de texto", ops: ["color", "tam", "autor"], ayuda: "Arrastre un recuadro.", gesto: "area" },
  dibujo: { titulo: "Dibujo libre", ops: ["color", "grosor", "opacidad", "autor"], ayuda: "Dibuje sobre la página.", gesto: "trazo" },
  linea: { titulo: "Línea", ops: ["color", "grosor", "autor"], gesto: "linea" },
  flecha: { titulo: "Flecha", ops: ["color", "grosor", "autor"], gesto: "linea" },
  rectangulo: { titulo: "Rectángulo", ops: ["color", "grosor", "relleno", "opacidad", "autor"], gesto: "area" },
  elipse: { titulo: "Elipse", ops: ["color", "grosor", "relleno", "opacidad", "autor"], gesto: "area" },
  sello: { titulo: "Sello", ops: ["sello", "color", "autor"], ayuda: "Arrastre un recuadro para estamparlo.", gesto: "area" },
  enlace: { titulo: "Enlaces", ayuda: "Arrastre un recuadro para crear un enlace, o haga clic en uno para quitarlo.", gesto: "area" },
  recortar: { titulo: "Recortar", ayuda: "Arrastre el área que desea conservar. Lo recortado se oculta, no se elimina.", gesto: "area" },
  censura: { titulo: "Marcar censura", ayuda: "Arrastre sobre lo que debe desaparecer. Nada se elimina hasta que aplique la censura.", gesto: "area", accion: ["Aplicar censura", () => aplicarCensura()] },
  crearcampo: { titulo: "Crear campos", ops: ["tipocampo"], ayuda: "Arrastre un recuadro para crear un campo, o haga clic en uno para eliminarlo.", gesto: "area" },
  firma: { titulo: "Firma manuscrita", ayuda: "Arrastre un recuadro para ubicar la firma.", gesto: "area" },
  firmadigital: { titulo: "Firma digital", ayuda: "Arrastre el recuadro donde aparecerá la firma.", gesto: "area" },
  medir: { titulo: "Medir distancia", ops: ["escala"], ayuda: "Arrastre entre dos puntos.", gesto: "linea" },
};
function modo(m) {
  E.editor?.fin(true);
  E.modo = m; E.sel = E.activo = null;
  $("#flotante").hidden = true;
  hojas.dataset.modo = m;
  hojas.dataset.cursor = MODOS[m].gesto && MODOS[m].gesto !== "texto" ? "cruz" : "";
  document.querySelectorAll("#herramientas [data-modo]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.modo === m)));
  pintarOpciones(); capas();
}
const OPC = {
  color: ["Color", "color"], marca: ["Color", "color"], tinta: ["Color", "color"], grosor: ["Grosor", "number", .5, 20, .5], tam: ["Tamaño", "number", 4, 200, .5],
  opacidad: ["Opacidad", "number", .1, 1, .1], escala: ["Escala 1:", "number", .01, 100000, "any"], negrita: ["Negrita", "check"], cursiva: ["Cursiva", "check"], relleno: ["Rellenar", "check"],
  parrafo: ["Seleccionar párrafos", "check"], autor: ["Autor", "text"], sello: ["Texto", "text"],
  familia: ["Fuente", [["sans", "Helvetica"], ["serif", "Times"], ["mono", "Courier"]]], tipocampo: ["Tipo", [["texto", "Texto"], ["multilinea", "Texto en varias líneas"], ["casilla", "Casilla"], ["desplegable", "Lista desplegable"], ["lista", "Lista"]]],
};
function pintarOpciones() {
  const m = MODOS[E.modo], o = $("#opciones");
  o.hidden = E.modo === "seleccion" || !doc();
  if (o.hidden) return;
  const act = E.activo?.clase === "objeto" ? E.activo : null;
  const nodos = (E.modo === "editar" && act?.tipo === "imagen" ? [] : m.ops || []).map(k => {
    const [t, tipo, min, max, step] = OPC[k];
    const cambio = ev => {
      const v = tipo === "check" ? ev.target.checked : tipo === "number" ? +ev.target.value : ev.target.value;
      if (tipo === "number" && !(v > 0)) return;
      pref[k] = v; guardarPref(); E.editor?.estilo();
      if (k === "parrafo") capas();
    };
    const e = Array.isArray(tipo) ? h("select", { onchange: cambio }, tipo.map(([v, x]) => h("option", { value: v, selected: v === pref[k] }, x)))
      : tipo === "check" ? h("input", { type: "checkbox", checked: pref[k], onchange: cambio })
        : h("input", { type: tipo, min, max, step, value: pref[k], oninput: cambio, style: tipo === "text" ? { width: "130px" } : {} });
    return h("label", {}, ...(tipo === "check" ? [e, t] : [t, e]));
  });
  if (act) {
    if (act.tipo === "imagen") nodos.push(h("button", { onclick: async () => { const [f] = await elegir("image/*"); if (f) op("reemplazar_imagen", { pagina_n: act.n, indice: act.indice, archivo: await leer(f) }); } }, "Reemplazar imagen"));
    nodos.push(h("button", { class: "peligro", onclick: borrarActivo }, "Eliminar"));
  }
  if (m.accion) nodos.push(h("button", { class: "principal", onclick: m.accion[1] }, m.accion[0]));
  o.replaceChildren(h("span", { class: "titulo" }, m.titulo), ...nodos, h("span", { class: "ayuda" }, act ? "" : m.ayuda || "Arrastre sobre la página."), h("span", { class: "estira" }), h("button", { onclick: () => modo("seleccion") }, "Terminar"));
}
function borrarActivo() {
  const a = E.activo;
  if (!a) return;
  if (a.clase === "nota") return op("borrar_comentario", { pagina_n: a.n, xref: a.xref });
  if (a.tipo === "imagen") return op("borrar_imagen", { pagina_n: a.n, indice: a.indice });
  E.editor?.fin(false);
  op("editar_texto", { pagina_n: a.n, lineas_bbox: a.lineas.map(l => l.bbox), texto: "" });
}

hojas.addEventListener("pointerdown", ev => {
  const k = ev.target.closest(".capa");
  if (!k || ev.button || ocupados || ev.target.closest(".editor,.obj")) return;
  const n = +k.parentElement.dataset.n, [w, a] = doc().paginas[n];
  const pos = e => { const r = k.getBoundingClientRect(); return [Math.min(w, Math.max(0, (e.clientX - r.left) / escala())), Math.min(a, Math.max(0, (e.clientY - r.top) / escala()))]; };
  const p0 = pos(ev), m = E.modo, gesto = MODOS[m].gesto || (m === "seleccion" ? "texto" : null);
  if (!gesto) return;
  if (document.activeElement !== document.body) document.activeElement.blur?.();
  ev.preventDefault();
  $("#flotante").hidden = true;
  if (E.activo) { E.activo = null; capas(); }
  if (gesto === "punto") return terminar(m, n, { punto: p0 });
  if (gesto === "texto") {
    const previa = E.sel;
    E.sel = null;
    if (previa) capa(previa.n);
    const i = palabraEn(n, p0, true);
    if (i < 0) return;
    const mover = e => { const p = pos(e), j = palabraEn(n, p); if (Math.hypot(p[0] - p0[0], p[1] - p0[1]) > 2) { E.sel = { n, a: i, b: j }; capa(n); } };
    return seguir(mover, e => {
      if (!E.sel) return;
      if (m === "seleccion") return flotanteSel(e.clientX, e.clientY);
      marcarSel(m.slice(5));
    });
  }
  const NS = "http://www.w3.org/2000/svg";
  if (gesto === "trazo" || gesto === "linea") {
    const svg = document.createElementNS(NS, "svg"), t = document.createElementNS(NS, "polyline"), et = h("div", { class: "medida" });
    t.setAttribute("fill", "none"); t.setAttribute("stroke", m === "medir" ? "#0b6e6e" : pref.color); t.setAttribute("stroke-width", (m === "medir" ? 1.5 : pref.grosor) * escala()); t.setAttribute("stroke-linecap", "round"); t.setAttribute("stroke-linejoin", "round");
    svg.append(t);
    k.querySelectorAll("svg,.medida").forEach(x => x.remove());
    k.append(svg);
    let ps = [p0];
    return seguir(e => {
      const p = pos(e);
      if (gesto === "trazo") { const u = ps.at(-1); if (Math.hypot(p[0] - u[0], p[1] - u[1]) > .7) ps.push(p); } else ps = [p0, p];
      t.setAttribute("points", ps.map(q => q.map(v => v * escala()).join()).join(" "));
      if (m === "medir") {
        const mm = Math.hypot(p[0] - p0[0], p[1] - p0[1]) * 25.4 / 72 * pref.escala;
        et.textContent = (mm >= 1000 ? (mm / 1000).toLocaleString("es-CO", { maximumFractionDigits: 3 }) + " m" : mm.toLocaleString("es-CO", { maximumFractionDigits: 1 }) + " mm");
        Object.assign(et.style, { left: p[0] * escala() + 10 + "px", top: p[1] * escala() + 10 + "px" });
        k.append(et);
      }
    }, () => { if (m !== "medir") { if (ps.length > 1) terminar(m, n, { puntos: ps }, svg); else svg.remove(); } });
  }
  const g = h("div", { class: "guia" });
  k.append(g);
  let r = null;
  seguir(e => { const p = pos(e); r = [Math.min(p[0], p0[0]), Math.min(p[1], p0[1]), Math.max(p[0], p0[0]), Math.max(p[1], p0[1])]; Object.assign(g.style, caja(r)); },
    () => { if (r && r[2] - r[0] > 4 && r[3] - r[1] > 4) terminar(m, n, { area: r }, g); else g.remove(); });
});
function seguir(mover, soltar) {
  const f = e => { removeEventListener("pointermove", mover); removeEventListener("pointerup", f); removeEventListener("pointercancel", f); soltar(e); };
  addEventListener("pointermove", mover); addEventListener("pointerup", f); addEventListener("pointercancel", f);
}

async function terminar(m, n, { punto, area, puntos }, guia) {
  const base = { pagina_n: n, autor: pref.autor, color_trazo: pref.color };
  try {
    if (m === "texto") {
      const v = await dialogo("Agregar texto", [{ id: "t", etiqueta: "Texto", tipo: "area" }], { accion: "Agregar" });
      if (v?.t.trim()) await op("agregar_texto", { pagina_n: n, x: punto[0], y: punto[1], texto: v.t, tam: pref.tam, color_texto: pref.tinta, familia: pref.familia, negrita: pref.negrita, cursiva: pref.cursiva });
    } else if (m === "nota") {
      const v = await dialogo("Nota", [{ id: "t", etiqueta: "Comentario", tipo: "area" }], { accion: "Agregar" });
      if (v?.t.trim()) await op("anotar", { ...base, tipo: "nota", puntos: [punto], contenido: v.t });
    } else if (m === "caja_texto") {
      const v = await dialogo("Cuadro de texto", [{ id: "t", etiqueta: "Texto", tipo: "area" }], { accion: "Agregar" });
      if (v?.t.trim()) await op("anotar", { ...base, tipo: m, area, contenido: v.t, tam: pref.tam });
    } else if (m === "dibujo") await op("anotar", { ...base, tipo: m, puntos: [puntos], grosor: pref.grosor, opacidad: pref.opacidad });
    else if (m === "linea" || m === "flecha") await op("anotar", { ...base, tipo: m, puntos, grosor: pref.grosor });
    else if (m === "rectangulo" || m === "elipse") await op("anotar", { ...base, tipo: m, area, grosor: pref.grosor, opacidad: pref.opacidad, relleno: pref.relleno ? pref.color : null });
    else if (m === "sello") await op("anotar", { ...base, tipo: m, area, contenido: pref.sello || "SELLO" });
    else if (m === "imagen" || m === "firma") {
      if (await op("insertar_imagen", { pagina_n: n, area, archivo: E.extra.imagen }) && m === "imagen") modo("seleccion");
    } else if (m === "censura") await op("marcar_censura", { pagina_n: n, rects: [area] });
    else if (m === "enlace") {
      await formOp("Crear enlace", [{ id: "uri", etiqueta: "Dirección web o correo", ejemplo: "https://…" }, { id: "pag", etiqueta: "O página del documento", tipo: "numero", min: 1, max: doc().paginas.length }], { accion: "Crear" },
        v => mut("agregar_enlace", { pagina_n: n, area, ...(v.pag ? { destino: v.pag - 1 } : { uri: v.uri.trim() }) }));
    } else if (m === "recortar") {
      const ps = await formOp("Recortar", [{ id: "cual", etiqueta: "Aplicar a", tipo: "select", opciones: [["esta", "Esta página"], ["todas", "Todas las páginas"]] }], { accion: "Recortar" }, v => mut("recortar", { paginas: v.cual === "esta" ? [n] : "todas", area }));
      if (ps) modo("seleccion");
    } else if (m === "crearcampo") {
      const multi = pref.tipocampo === "multilinea", tipo = multi ? "texto" : pref.tipocampo, lista = tipo === "lista" || tipo === "desplegable";
      await formOp("Nuevo campo", [{ id: "nombre", etiqueta: "Nombre del campo" }, ...(lista ? [{ id: "ops", etiqueta: "Opciones (una por renglón)", tipo: "area" }] : [])], { accion: "Crear" },
        v => mut("crear_campo", { pagina_n: n, tipo, nombre: v.nombre, area, multilinea: multi, ...(lista ? { opciones: v.ops.split("\n").map(x => x.trim()).filter(Boolean) } : {}) }));
    } else if (m === "firmadigital") {
      const ok = await formOp("Firmar con certificado", [
        { id: "cert", etiqueta: "Certificado (.p12 o .pfx)", tipo: "archivo", acepta: ".p12,.pfx" }, { id: "clave", etiqueta: "Clave del certificado", tipo: "clave" },
        { id: "motivo", etiqueta: "Motivo (opcional)" }, { id: "lugar", etiqueta: "Lugar (opcional)" }, { id: "img", etiqueta: "Imagen de la firma (opcional)", tipo: "archivo", acepta: "image/*" },
      ], { accion: "Firmar", nota: "El certificado y la clave se usan una vez y no se almacenan." }, async v => {
        if (!v.cert[0]) throw new ErrorServidor("Elija el archivo del certificado.");
        return mutar(`doc/${E.act}/firmar`, { certificado: await leer(v.cert[0]), clave: v.clave, pagina_n: n, area, motivo: v.motivo, lugar: v.lugar, imagen: v.img[0] ? await leer(v.img[0]) : null });
      });
      if (ok) modo("seleccion");
    }
  } finally { guia?.remove(); }
}

// ------------------------------------------------------------ acciones
const POS = [["abajo-centro", "Abajo, centro"], ["abajo-derecha", "Abajo, derecha"], ["abajo-izquierda", "Abajo, izquierda"], ["arriba-centro", "Arriba, centro"], ["arriba-derecha", "Arriba, derecha"], ["arriba-izquierda", "Arriba, izquierda"]];
const seleccionadas = () => E.elegidas.size ? elegidasOrden() : [paginaActual()];
const exportar = cuerpo => pedir(`doc/${E.act}/exportar`, cuerpo).then(bajarRespuesta);

async function aplicarCensura() {
  if (await dialogo("Aplicar censura", [], { nota: "Se eliminará del documento todo el contenido marcado: texto, píxeles de imágenes, comentarios y campos. Guarde el resultado con otro nombre si necesita conservar el original.", accion: "Aplicar censura" }))
    if (await op("aplicar_censura")) modo("seleccion");
}
async function insertarImagen() {
  const [f] = await elegir("image/*");
  if (f) { E.extra.imagen = await leer(f); modo("imagen"); }
}
async function combinar() {
  const v = await dialogo("Combinar archivos", [{ id: "fs", etiqueta: "Archivos (PDF, imágenes, texto u Office)", tipo: "archivo", multiple: true }], { nota: "Se unen en orden alfabético por nombre. Después puede reordenar las páginas en el panel.", accion: "Combinar" });
  if (v?.fs.length) await trabajar(async () => {
    const fs = v.fs.sort((a, b) => a.name.localeCompare(b.name, "es", { numeric: true })), archivos = [];
    for (const f of fs) archivos.push({ nombre: f.name, archivo: await leer(f) });
    recibir(await (await pedir("combinar", { archivos })).json(), true);
  });
}
async function comparar() {
  const otros = E.docs.filter(d => d.id !== E.act);
  if (!otros.length) return aviso("Abra también la otra versión del documento para compararla.", true);
  const v = await dialogo("Comparar documentos", [{ id: "b", etiqueta: `Comparar ${doc().nombre} (versión anterior) con`, tipo: "select", opciones: otros.map(d => [d.id, d.nombre]) }], { accion: "Comparar" });
  if (v) await trabajar(async () => {
    const r = await (await pedir("comparar", { a: E.act, b: v.b })).json();
    recibir(r.info, true);
    $("#ocupado").hidden = true;
    dialogo(r.cambios.length ? `${r.cambios.length} diferencia(s) de texto` : "Sin diferencias de texto", [], {
      soloCerrar: true, nota: "Compara solo el texto; no detecta cambios en imágenes ni en el diseño.",
      cuerpo: r.cambios.map(c => h("div", { class: "tarjeta" }, h("small", {}, `${c.tipo} · pág. ${c.pagina_a + 1} → ${c.pagina_b + 1}`), c.antes && h("div", {}, "− " + c.antes), c.despues && h("div", {}, "+ " + c.despues))),
    });
  });
}
async function firmaManuscrita() {
  const lienzo = h("canvas", { width: 840, height: 300, "aria-label": "Área para dibujar la firma" }), c = lienzo.getContext("2d");
  Object.assign(c, { lineWidth: 5, lineCap: "round", lineJoin: "round", strokeStyle: "#10204a" });
  let usado = false;
  lienzo.onpointerdown = ev => {
    ev.preventDefault();
    const p = e => { const r = lienzo.getBoundingClientRect(); return [(e.clientX - r.left) * 840 / r.width, (e.clientY - r.top) * 300 / r.height]; };
    c.beginPath(); c.moveTo(...p(ev)); usado = true;
    seguir(e => { c.lineTo(...p(e)); c.stroke(); }, () => {});
  };
  const v = await dialogo("Firma manuscrita", [{ nodo: lienzo }, { nodo: h("button", { type: "button", onclick: () => { c.clearRect(0, 0, 840, 300); usado = false; } }, "Borrar trazo") }, { id: "img", etiqueta: "O use una imagen", tipo: "archivo", acepta: "image/*" }],
    { accion: "Ubicar en la página", nota: "Es una imagen de su firma; no verifica identidad ni integridad. Para eso use la firma digital." });
  if (!v) return;
  if (v.img[0]) E.extra.imagen = await leer(v.img[0]);
  else if (usado) E.extra.imagen = recortarLienzo(lienzo);
  else return aviso("Dibuje la firma o elija una imagen.", true);
  modo("firma");
}
function recortarLienzo(l) {
  const { width: w, height: a } = l, d = l.getContext("2d").getImageData(0, 0, w, a).data;
  let x0 = w, y0 = a, x1 = 0, y1 = 0;
  for (let y = 0; y < a; y++) for (let x = 0; x < w; x++) if (d[(y * w + x) * 4 + 3]) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  const r = h("canvas", { width: x1 - x0 + 9, height: y1 - y0 + 9 });
  r.getContext("2d").drawImage(l, 4 - x0, 4 - y0);
  return r.toDataURL("image/png");
}
async function validarFirmas() {
  await trabajar(async () => {
    const fs = await (await pedir(`doc/${E.act}/firmas`)).json();
    $("#ocupado").hidden = true;
    dialogo(fs.length ? "Firmas del documento" : "El documento no tiene firmas digitales", [], {
      soloCerrar: true, nota: fs.length ? "La integridad se comprueba en este equipo. La confianza en el emisor y la revocación deben verificarse con la entidad de certificación." : "",
      cuerpo: fs.map(f => h("div", { class: "tarjeta" }, h("strong", {}, f.firmante || f.campo), h("div", {}, f.error || (f.integra ? "Íntegra: el contenido firmado no ha cambiado." : "NO válida: el contenido fue alterado o la firma está dañada.")),
        !f.error && h("small", {}, `${f.fecha} · ${f.cubre_todo ? "cubre todo el archivo" : "hubo agregados después de firmar"} · emisor ${f.confiable ? "de confianza" : "no verificado"}`))),
    });
  });
}
const convertir = (formato, titulo, extra = [], nota) => formOp(titulo, [campoPaginas(), ...extra], { accion: "Convertir", nota }, async v => { await exportar({ ...v, formato }); if (!E.capacidades.escritorio) aviso("Archivo generado."); });
const PPP = { id: "ppp", etiqueta: "Resolución (ppp)", tipo: "numero", valor: 150, min: 36, max: 600 };
const FUENTE_MARCA = [{ id: "texto", etiqueta: "Texto", valor: "BORRADOR" }, { id: "img", etiqueta: "O una imagen", tipo: "archivo", acepta: "image/*" }];

const GRUPOS = [
  ["Editar", [
    ["Editar texto e imágenes", "editar"], ["Agregar texto", "texto"], ["Insertar imagen", insertarImagen],
    ["Buscar y reemplazar", () => formOp("Buscar y reemplazar", [{ id: "buscar", etiqueta: "Buscar" }, { id: "por", etiqueta: "Reemplazar por" }, { id: "mayusculas", etiqueta: "Distinguir mayúsculas", tipo: "check" }, campoPaginas()], { accion: "Reemplazar todo" }, v => mut("reemplazar", v))],
    ["Encabezado y pie", () => formOp("Encabezado y pie", [{ id: "plantilla", etiqueta: "Texto", valor: "Página {pagina} de {total}" }, { id: "posicion", etiqueta: "Posición", tipo: "select", opciones: POS }, { id: "tam", etiqueta: "Tamaño", tipo: "numero", valor: 9, min: 4, paso: "any" }, { id: "color_texto", etiqueta: "Color", tipo: "color", valor: "#000000" }, campoPaginas()], { nota: "Admite {pagina}, {total} y {fecha}.", accion: "Agregar" }, v => mut("encabezado_pie", v))],
    ["Numeración Bates", () => formOp("Numeración Bates", [{ id: "plantilla", etiqueta: "Formato", valor: "FOLIO-{n}" }, { id: "inicio", etiqueta: "Primer número", tipo: "numero", valor: 1, min: 0 }, { id: "digitos", etiqueta: "Dígitos", tipo: "numero", valor: 6, min: 1, max: 12 }, { id: "posicion", etiqueta: "Posición", tipo: "select", opciones: POS, valor: "abajo-derecha" }, campoPaginas()], { nota: "{n} es el consecutivo.", accion: "Numerar" }, v => mut("encabezado_pie", v))],
    ["Marca de agua", () => formOp("Marca de agua", [...FUENTE_MARCA, { id: "tam", etiqueta: "Tamaño del texto", tipo: "numero", valor: 72, min: 6 }, { id: "color_texto", etiqueta: "Color del texto", tipo: "color", valor: "#b00020" }, { id: "opacidad", etiqueta: "Opacidad (0 a 1)", tipo: "numero", valor: .2, min: .05, max: 1, paso: .05 }, { id: "angulo", etiqueta: "Ángulo del texto", tipo: "numero", valor: 45, min: -180, max: 180 }, { id: "detras", etiqueta: "Detrás del contenido", tipo: "check" }, campoPaginas()], { accion: "Agregar" }, async ({ img, ...v }) => mut("marca_agua", { ...v, archivo: img[0] ? await leer(img[0]) : null }))],
    ["Color de fondo", () => formOp("Color de fondo", [{ id: "color_fondo", etiqueta: "Color", tipo: "color", valor: "#fffbe8" }, campoPaginas()], {}, v => mut("fondo", v))],
    ["Enlaces", "enlace"],
  ]],
  ["Comentar", [["Nota", "nota"], ["Resaltar", "marcaresaltar"], ["Subrayar", "marcasubrayar"], ["Tachar", "marcatachar"], ["Subrayado ondulado", "marcaondulado"], ["Cuadro de texto", "caja_texto"], ["Dibujo libre", "dibujo"], ["Línea", "linea"], ["Flecha", "flecha"], ["Rectángulo", "rectangulo"], ["Elipse", "elipse"], ["Sello", "sello"], ["Medir distancia", "medir"],
    ["Eliminar todos", async () => { if (await dialogo("¿Eliminar todos los comentarios?", [], { accion: "Eliminar" })) op("borrar_comentarios"); }]]],
  ["Organizar páginas", [
    ["Girar a la derecha", () => op("rotar", { paginas: seleccionadas(), grados: 90 })], ["Girar a la izquierda", () => op("rotar", { paginas: seleccionadas(), grados: -90 })],
    ["Eliminar páginas", () => formOp("Eliminar páginas", [{ ...campoPaginas(), etiqueta: "Páginas", valor: textoRango(seleccionadas()) }], { accion: "Eliminar" }, v => { if (!v.paginas) throw new ErrorServidor("Indique las páginas que desea eliminar."); return mut("eliminar_paginas", v); })],
    ["Duplicar", () => op("duplicar", { paginas: seleccionadas() })], ["Insertar página en blanco", () => op("insertar_blanco", { posicion: paginaActual() + 1 })],
    ["Insertar desde archivo", async () => { const [f] = await elegir(); if (f) op("insertar_archivo", { posicion: paginaActual() + 1, archivo: await leer(f), nombre: f.name }); }],
    ["Extraer páginas", () => formOp("Extraer páginas a un PDF nuevo", [{ ...campoPaginas(), valor: textoRango(seleccionadas()) }], { accion: "Extraer" }, v => exportar({ ...v, formato: "pdf" }))],
    ["Dividir", () => formOp("Dividir documento", [{ id: "modo", etiqueta: "Dividir", tipo: "select", opciones: [["cada", "Cada cierto número de páginas"], ["marcadores", "Por marcadores de primer nivel"]] }, { id: "valor", etiqueta: "Páginas por archivo", tipo: "numero", valor: 1, min: 1 }], { accion: "Dividir" }, v => exportar({ ...v, formato: "dividir" }))],
    ["Recortar", "recortar"], ["Quitar recorte", () => op("quitar_recorte", { paginas: E.elegidas.size ? elegidasOrden() : "todas" })],
  ]],
  ["Combinar y comparar", [["Combinar archivos", combinar, true], ["Comparar versiones", comparar]]],
  ["Formularios", [["Crear campos", "crearcampo"], ["Exportar datos (CSV)", () => trabajar(() => exportar({ formato: "csv" }))], ["Acoplar formulario y comentarios", async () => { if (await dialogo("Acoplar", [], { nota: "Los campos y comentarios pasan a ser contenido fijo de la página y dejan de ser editables.", accion: "Acoplar" })) op("aplanar"); }]]],
  ["Firmar", [["Firma manuscrita", firmaManuscrita], ["Firma digital con certificado", "firmadigital"], ["Validar firmas", validarFirmas],
    ["Crear certificado propio", () => formOp("Crear certificado autofirmado", [{ id: "nombre", etiqueta: "Nombre del titular" }, { id: "correo", etiqueta: "Correo (opcional)" }, { id: "clave", etiqueta: "Clave (mínimo 6 caracteres)", tipo: "clave" }], { accion: "Crear", nota: "Sirve para detectar alteraciones. No lo respalda una entidad de certificación, así que terceros verán el emisor como no verificado." }, v => pedir("certificado", v).then(bajarRespuesta)), true]]],
  ["Proteger", [
    ["Poner contraseña", () => formOp("Proteger con contraseña", [{ id: "apertura", etiqueta: "Contraseña para abrir", tipo: "clave" }, { id: "propietario", etiqueta: "Contraseña de propietario (permisos)", tipo: "clave" }, ...[["imprimir", "Imprimir"], ["copiar", "Copiar contenido"], ["modificar", "Modificar"], ["comentar", "Comentar"], ["formularios", "Llenar formularios"]].map(([k, t]) => ({ id: "p_" + k, etiqueta: t, tipo: "check", valor: true }))], { nota: "Cifrado AES de 256 bits. Los permisos marcados se conceden a quien abra sin ser propietario; su cumplimiento depende del programa lector. Si olvida la contraseña no podrá recuperarla.", accion: "Proteger" },
      async v => { await mutar(`doc/${E.act}/proteger`, { apertura: v.apertura, propietario: v.propietario, permisos: Object.keys(v).filter(k => k.startsWith("p_") && v[k]).map(k => k.slice(2)) }); aviso("La protección se aplicará al guardar."); })],
    ["Quitar contraseña", () => doc().protegido ? trabajar(() => mutar(`doc/${E.act}/proteger`, { quitar: true }).then(() => aviso("Se guardará sin contraseña."))) : aviso("El documento no tiene contraseña.")],
    ["Marcar censura", "censura"],
    ["Buscar y marcar censura", () => formOp("Buscar y marcar censura", [{ id: "patron", etiqueta: "Buscar", tipo: "select", opciones: [["", "El texto que escriba"], ["documento", "Cédulas y NIT (6 a 10 dígitos)"], ["correo", "Correos electrónicos"], ["celular", "Celulares de Colombia"], ["tarjeta", "Números de tarjeta"]] }, { id: "texto", etiqueta: "Texto" }, campoPaginas()], { accion: "Marcar", nota: "La búsqueda por patrón puede omitir o incluir datos de más. Revise las marcas antes de aplicar." }, v => mut("buscar_censura", { ...v, patron: v.patron || null }).then(r => { if (r) modo("censura"); }))],
    ["Aplicar censura", aplicarCensura],
    ["Quitar información oculta", async () => { if (await dialogo("Quitar información oculta", [], { nota: "Elimina metadatos, adjuntos, JavaScript, texto oculto (incluida la capa de OCR) y miniaturas.", accion: "Quitar" })) op("limpiar_ocultos"); }],
  ]],
  ["Convertir", [
    ["A Word", () => convertir("docx", "Convertir a Word", [], "El diseño complejo puede requerir ajustes.")],
    ["A Excel", () => convertir("xlsx", "Convertir a Excel", [{ id: "numeros", etiqueta: "Formato de cifras en el PDF", tipo: "select", opciones: [["co", "1.234.567,89"], ["us", "1,234,567.89"], ["texto", "Dejar todo como texto"]] }], "Una hoja por tabla. Concilie los totales con el PDF antes de usar las cifras.")],
    ["A PowerPoint", () => convertir("pptx", "Convertir a PowerPoint", [PPP], "Cada página queda como imagen en una diapositiva.")],
    ["A imágenes PNG", () => convertir("png", "Convertir a PNG", [PPP])], ["A imágenes JPG", () => convertir("jpg", "Convertir a JPG", [PPP])], ["A texto", () => convertir("txt", "Convertir a texto")], ["A HTML", () => convertir("html", "Convertir a HTML")],
  ]],
  ["Escaneo y tamaño", [
    ["Reconocer texto (OCR)", () => {
      const l = E.capacidades.ocr;
      if (!l.length) return aviso("Instale Tesseract para usar el OCR. Las instrucciones están en el README.", true);
      return formOp("Reconocer texto", [{ id: "idioma", etiqueta: "Idioma", tipo: "select", valor: l.includes("spa") ? "spa" : l[0], opciones: [...(l.includes("spa") && l.includes("eng") ? [["spa+eng", "Español e inglés"]] : []), ...l.map(x => [x, { spa: "Español", eng: "Inglés" }[x] || x])] }, { id: "forzar", etiqueta: "Forzar en páginas que ya tienen texto", tipo: "check" }, campoPaginas()], { accion: "Reconocer", nota: "Agrega texto buscable sin alterar la imagen. Revise cifras y nombres." }, v => mut("ocr", v));
    }],
    ["Reducir tamaño", () => formOp("Reducir tamaño", [{ id: "nivel", etiqueta: "Compresión", tipo: "select", valor: "media", opciones: [["baja", "Baja (200 ppp)"], ["media", "Media (150 ppp)"], ["alta", "Alta (96 ppp)"]] }], { nota: `Tamaño actual: ${Math.round(doc().bytes / 1024).toLocaleString("es-CO")} KB.`, accion: "Reducir" }, v => mut("comprimir", v))],
    ["Propiedades", () => { const m = doc().metadatos; return formOp("Propiedades del documento", [{ id: "titulo", etiqueta: "Título", valor: m.title }, { id: "autor", etiqueta: "Autor", valor: m.author }, { id: "asunto", etiqueta: "Asunto", valor: m.subject }, { id: "palabras", etiqueta: "Palabras clave", valor: m.keywords }], { nota: [m.creator && "Creado con " + m.creator, m.producer && "Generado por " + m.producer].filter(Boolean).join(". "), accion: "Guardar" }, v => mut("metadatos", v)); }],
  ]],
];
$("#herramientas").append(...GRUPOS.map(([t, xs], i) => h("details", { open: i < 2 }, h("summary", {}, t), h("div", { class: "lista" }, xs.map(([n, a, libre]) =>
  typeof a === "string" ? h("button", { "data-doc": true, "data-modo": a, "aria-pressed": "false", onclick: () => modo(E.modo === a ? "seleccion" : a) }, n)
    : h("button", { "data-doc": !libre, onclick: () => { if (E.modo !== "seleccion" && doc()) modo("seleccion"); a(); } }, n))))));

// ------------------------------------------------------------ panel lateral
const SOLAPAS = { paginas: "Páginas", marcadores: "Marcadores", comentarios: "Notas", adjuntos: "Adjuntos", buscar: "Buscar" };
async function pintarPanel() {
  $("#solapas").replaceChildren(...Object.entries(SOLAPAS).map(([k, t]) => h("button", { role: "tab", "aria-selected": String(E.solapa === k), onclick: () => { E.solapa = k; pintarPanel(); } }, t)));
  const d = doc(), y = panel.scrollTop, version = d?.version;
  if (!d) return panel.replaceChildren(h("p", { class: "vacio" }, "Sin documento."));
  let nodos = [];
  if (E.solapa === "paginas") nodos = panelPaginas(d);
  else if (E.solapa === "marcadores") nodos = panelMarcadores(d);
  else if (E.solapa === "adjuntos") nodos = panelAdjuntos(d);
  else if (E.solapa === "buscar") nodos = E.hallazgos.length ? [h("p", { class: "vacio" }, `${E.hallazgos.length} coincidencia(s)`), ...E.hallazgos.map(x => h("button", { class: "item", onclick: () => irA(x.pagina, x.bbox) }, h("small", {}, `Página ${x.pagina + 1}`), x.contexto))] : [h("p", { class: "vacio" }, "Escriba en el buscador de arriba y pulse Intro.")];
  else {
    let cs = [];
    try { cs = await (await pedir(`doc/${d.id}/comentarios`)).json(); } catch (e) { aviso(e.message, true); }
    if (doc()?.id !== d.id || doc().version !== version || E.solapa !== "comentarios") return;
    nodos = cs.length ? cs.map(tarjetaNota) : [h("p", { class: "vacio" }, "No hay comentarios.")];
  }
  panel.replaceChildren(...nodos);
  panel.scrollTop = y;
  panel.querySelector(".activo")?.scrollIntoView({ block: "nearest" });
}

function panelPaginas(d) {
  let origen = null;
  const mover = destino => {
    const ps = E.elegidas.has(origen) ? elegidasOrden() : [origen], resto = d.paginas.map((_, i) => i).filter(i => !ps.includes(i));
    const p = resto.findIndex(i => i >= destino), orden = [...resto];
    orden.splice(p < 0 ? orden.length : p, 0, ...ps);
    E.elegidas.clear();
    if (orden.some((v, i) => v !== i)) op("ordenar", { orden }); else pintarPanel();
  };
  return [h("div", { class: "fila" }, h("button", { onclick: () => { E.elegidas = new Set(E.elegidas.size === d.paginas.length ? [] : d.paginas.map((_, i) => i)); pintarPanel(); } }, E.elegidas.size === d.paginas.length ? "Ninguna" : "Todas"), h("span", { class: "vacio" }, E.elegidas.size ? `${E.elegidas.size} elegida(s)` : "Arrastre para reordenar")),
    h("div", { class: "minis" }, d.paginas.map(([w, a], i) => h("button", {
      class: "mini", draggable: "true", "aria-selected": String(E.elegidas.has(i)), "aria-label": `Página ${i + 1}`,
      onclick: ev => {
        if (ev.ctrlKey || ev.metaKey) E.elegidas.has(i) ? E.elegidas.delete(i) : E.elegidas.add(i);
        else if (ev.shiftKey && E.ancla != null) for (let k = Math.min(E.ancla, i); k <= Math.max(E.ancla, i); k++) E.elegidas.add(k);
        else { E.elegidas = new Set([i]); irA(i); }
        E.ancla = i; pintarPanel();
      },
      ondragstart: ev => { origen = i; ev.dataTransfer.setData("text/plain", String(i)); ev.dataTransfer.effectAllowed = "move"; },
      ondragover: ev => { if (origen != null) { ev.preventDefault(); ev.currentTarget.classList.add("destino"); } },
      ondragleave: ev => ev.currentTarget.classList.remove("destino"),
      ondrop: ev => { ev.preventDefault(); ev.stopPropagation(); if (origen != null) mover(i > origen ? i + 1 : i); },
      ondragend: () => { origen = null; },
    }, h("img", { loading: "lazy", alt: "", draggable: "false", src: `/api/doc/${d.id}/pagina/${i}?z=${(200 / w).toFixed(3)}&v=${d.version}`, style: { aspectRatio: `${w}/${a}` } }), String(i + 1))))];
}
function panelMarcadores(d) {
  const t = d.marcadores.map(m => m.slice(0, 3)), poner = lista => op("marcadores", { lista });
  const pedirNombre = (titulo, valor) => dialogo(titulo, [{ id: "t", etiqueta: "Título", valor }], { accion: "Guardar" });
  return [h("div", { class: "fila" }, h("button", { onclick: async () => {
    const n = paginaActual() + 1, v = await pedirNombre(`Marcador a la página ${n}`, "");
    if (v?.t.trim()) { const i = t.findIndex(m => m[2] > n), l = [...t]; l.splice(i < 0 ? l.length : i, 0, [1, v.t.trim(), n]); poner(l); }
  } }, "Agregar en esta página")),
  ...(t.length ? t.map(([n, titulo, p], i) => h("div", { class: "marcador", style: { paddingLeft: (n - 1) * 12 + "px" } },
    h("button", { class: "item", onclick: () => irA(p - 1) }, titulo),
    h("button", { title: "Subir un nivel", "aria-label": "Subir un nivel", disabled: n < 2, onclick: () => poner(t.map((m, j) => j === i ? [n - 1, titulo, p] : m)) }, "‹"),
    h("button", { title: "Bajar un nivel", "aria-label": "Bajar un nivel", disabled: !i || n > t[i - 1][0], onclick: () => poner(t.map((m, j) => j === i ? [n + 1, titulo, p] : m)) }, "›"),
    h("button", { title: "Cambiar nombre", "aria-label": "Cambiar nombre", onclick: async () => { const v = await pedirNombre("Cambiar nombre", titulo); if (v?.t.trim()) poner(t.map((m, j) => j === i ? [n, v.t.trim(), p] : m)); } }, "✎"),
    h("button", { title: "Eliminar", "aria-label": "Eliminar", onclick: () => poner(t.filter((_, j) => j !== i)) }, "✕"))) : [h("p", { class: "vacio" }, "No hay marcadores.")])];
}
function panelAdjuntos(d) {
  return [h("div", { class: "fila" }, h("button", { onclick: async () => { const [f] = await elegir(); if (f) op("adjuntar", { nombre: f.name, archivo: await leer(f) }); } }, "Adjuntar archivo")),
    ...(d.adjuntos.length ? d.adjuntos.map(n => h("div", { class: "marcador" }, h("button", { class: "item", title: "Descargar", onclick: () => trabajar(() => pedir(`doc/${d.id}/adjunto?nombre=${encodeURIComponent(n)}`).then(bajarRespuesta)) }, n), h("button", { "aria-label": `Quitar ${n}`, onclick: () => op("quitar_adjunto", { nombre: n }) }, "✕"))) : [h("p", { class: "vacio" }, "No hay adjuntos.")])];
}
function tarjetaNota(c) {
  const activo = E.activo?.clase === "nota" && E.activo.xref === c.xref, f = /D:(\d{4})(\d\d)(\d\d)/.exec(c.fecha || "");
  const cab = h("small", {}, [`Pág. ${c.pagina + 1}`, c.autor, f && `${f[3]}/${f[2]}/${f[1]}`].filter(Boolean).join(" · "));
  const nombre = NOMBRE_NOTA[c.tipo] || c.tipo;
  if (!activo) return h("button", { class: "item", onclick: () => { E.activo = { clase: "nota", n: c.pagina, xref: c.xref }; if (E.modo !== "seleccion") { const a = E.activo; modo("seleccion"); E.activo = a; } irA(c.pagina, c.bbox); capas(); pintarPanel(); } }, h("strong", {}, nombre), cab, c.contenido);
  const t = h("textarea", { "aria-label": "Comentario", value: c.contenido });
  return h("div", { class: "tarjeta activo" }, h("strong", {}, nombre), h("div", {}, cab), c.tipo !== "Redact" && t,
    h("div", { class: "fila", style: { margin: 0 } }, c.tipo !== "Redact" && h("button", { class: "principal", onclick: () => op("editar_comentario", { pagina_n: c.pagina, xref: c.xref, contenido: t.value }) }, "Guardar"), h("button", { class: "peligro", onclick: borrarActivo }, "Eliminar")));
}

// ------------------------------------------------------------ eventos globales
$("#b-abrir").onclick = $("#i-abrir").onclick = abrir;
$("#i-combinar").onclick = combinar;
$("#i-nuevo").onclick = () => trabajar(async () => recibir(await (await pedir("nuevo", {})).json(), true));
$("#b-guardar").onclick = () => guardar(false);
$("#b-como").onclick = () => guardar(true);
$("#b-imprimir").onclick = () => E.capacidades.escritorio ? trabajar(() => pedir(`escritorio/imprimir/${E.act}`, {})) : window.open(`/api/doc/${E.act}/ver.pdf`, "_blank");
const historial = s => trabajar(async () => recibir(await (await pedir(`doc/${E.act}/historial/${s}`, {})).json()));
$("#b-deshacer").onclick = () => historial("deshacer");
$("#b-rehacer").onclick = () => historial("rehacer");
$("#b-menos").onclick = () => zoom(E.zoom / 1.2);
$("#b-mas").onclick = () => zoom(E.zoom * 1.2);
$("#b-zoom").onclick = () => zoomAncho();
$("#n-pagina").onchange = ev => { const n = parseInt(ev.target.value, 10); if (n >= 1 && n <= doc().paginas.length) irA(n - 1); ev.target.blur(); paginaVisible(); };
$("#f-buscar").onsubmit = ev => {
  ev.preventDefault();
  const q = $("#q").value.trim();
  if (doc()) trabajar(async () => {
    E.hallazgos = q ? await (await pedir(`doc/${E.act}/buscar?q=${encodeURIComponent(q)}`)).json() : [];
    E.solapa = "buscar";
    capas(); pintarPanel();
    if (E.hallazgos[0]) irA(E.hallazgos[0].pagina, E.hallazgos[0].bbox); else if (q) aviso("No se encontró. Si es un escaneo, use el reconocimiento de texto.");
  });
};
visor.addEventListener("wheel", ev => { if (ev.ctrlKey && doc()) { ev.preventDefault(); zoom(E.zoom * (ev.deltaY < 0 ? 1.1 : 1 / 1.1)); } }, { passive: false });
addEventListener("keydown", ev => {
  if (document.querySelector("dialog[open]")) return;
  const escribe = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName), c = ev.ctrlKey || ev.metaKey, k = ev.key.toLowerCase();
  const hacer = f => { ev.preventDefault(); f(); };
  if (c && k === "o") return hacer(abrir);
  if (!doc()) return;
  if (c && k === "s") return hacer(() => guardar(ev.shiftKey));
  if (c && k === "p") return hacer($("#b-imprimir").onclick);
  if (c && k === "f") return hacer(() => $("#q").focus());
  if (escribe) return;
  if (c && k === "z") return hacer(() => ev.shiftKey ? doc().rehacer && historial("rehacer") : doc().deshacer && historial("deshacer"));
  if (c && k === "y") return hacer(() => doc().rehacer && historial("rehacer"));
  if (c && k === "c" && E.sel) return hacer(copiar);
  if ((k === "delete" || k === "backspace") && E.activo) return hacer(borrarActivo);
  if (k === "escape") modo("seleccion");
});
addEventListener("dragover", ev => { if (ev.dataTransfer.types.includes("Files")) { ev.preventDefault(); document.body.classList.add("arrastre"); } });
addEventListener("dragleave", ev => { if (!ev.relatedTarget) document.body.classList.remove("arrastre"); });
addEventListener("drop", async ev => {
  document.body.classList.remove("arrastre");
  if (!ev.dataTransfer.files.length) return;
  ev.preventDefault();
  const items = [...ev.dataTransfer.items].filter(i => i.kind === "file").map(i => [i.getAsFile(), E.capacidades.escritorio ? null : i.getAsFileSystemHandle?.()]);
  await trabajar(async () => { for (const [f, m] of items) await abrirArchivo(f, m && await m); });
});
addEventListener("beforeunload", ev => { if (!E.capacidades.escritorio && E.docs.some(d => d.sin_guardar)) ev.preventDefault(); });

trabajar(async () => {
  const s = await (await pedir("estado")).json();
  E.capacidades = s;
  E.docs = s.documentos;
  activar(E.docs.at(-1)?.id ?? null);
  if (s.escritorio) novedades();
});
