function normalizarDocente(texto) {
  return texto.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

const gruposHoras = [...document.querySelectorAll('[data-grupo-resumen]')];
const resumenAsignatura = document.querySelector('[data-resumen-asignatura]');
const formatoHoras = new Intl.NumberFormat('es', { maximumFractionDigits: 2 });
const media = valores => valores.length ? valores.reduce((total, horas) => total + horas, 0) / valores.length : 0;
const distintos = valores => new Set(valores.map(valor => Math.round(valor * 1000000))).size > 1;

function actualizarAsignatura() {
  if (!resumenAsignatura) return;
  const comunes = gruposHoras.map(grupo => Number(grupo.dataset.comunes) + Number(grupo.dataset.fusionComunes));
  const pequenas = gruposHoras.map(grupo => Number(grupo.dataset.pequenas) + Number(grupo.dataset.fusionPequenas));
  const totales = comunes.map((horas, i) => horas + pequenas[i]);
  const ects = Number(resumenAsignatura.dataset.ects);
  for (const [horas, celdaHoras, celdaEcts] of [
    [comunes, '[data-media-comunes]', '[data-comunes-ects]'],
    [pequenas, '[data-media-pequenas]', '[data-pequenas-ects]'],
    [totales, '[data-media-total]', '[data-media-ects]'],
  ]) {
    const promedio = media(horas);
    resumenAsignatura.querySelector(celdaHoras).textContent = formatoHoras.format(promedio);
    resumenAsignatura.querySelector(celdaEcts).textContent = ects && horas.length
      ? formatoHoras.format(promedio / ects) : '—';
  }
  resumenAsignatura.querySelector('[data-aviso-pequenas]').hidden = !distintos(pequenas);
  resumenAsignatura.querySelector('[data-aviso-ects]').hidden = !distintos(totales) || !ects;
}

for (const grupo of document.querySelectorAll('[data-horas-clase]')) {
  const tabla = grupo.querySelector('[data-filas-horas]');
  const plantilla = grupo.querySelector('[data-plantilla-horas]');
  const total = grupo.querySelector('[name$="-TOTAL_FORMS"]');
  const buscador = grupo.querySelector('[data-buscar-docente]');
  const desdoblar = grupo.querySelector('[data-desdoblar]');
  const datosDesdoble = grupo.querySelector('[data-datos-desdoble]');
  const numero = grupo.querySelector('[data-numero-subgrupos]');
  const anadir = grupo.querySelector('[data-anadir-horas]');

  function filtrarDocentes() {
    const terminos = normalizarDocente(buscador.value).trim().split(/\s+/);
    for (const selector of tabla.querySelectorAll('[data-selector-docente]')) {
      for (const opcion of selector.options) {
        opcion.hidden = Boolean(opcion.value && !opcion.selected &&
          !terminos.every(termino => normalizarDocente(opcion.text).includes(termino)));
      }
    }
  }

  function actualizarGrupo() {
    datosDesdoble.hidden = !desdoblar.checked;
    numero.disabled = !desdoblar.checked;
    const cantidad = desdoblar.checked ? Number(numero.value) : 0;
    const horas = Array.from({ length: cantidad + 1 }, () => 0);
    let tieneHorasFuera = false;
    for (const fila of tabla.querySelectorAll('tr:not([hidden])')) {
      for (const campo of fila.querySelectorAll('[data-horas-indice]')) {
        const indice = Number(campo.dataset.horasIndice);
        const celda = campo.closest('[data-entrada-subgrupo]');
        const valor = Number(campo.value);
        if (celda) celda.hidden = indice > cantidad && !valor && !celda.querySelector('.errorlist');
        if (indice <= cantidad) horas[indice] += Number.isFinite(valor) ? valor : 0;
        else if (!celda.hidden) tieneHorasFuera = true;
      }
    }
    tabla.closest('table').classList.toggle('sin-subgrupos', !cantidad && !tieneHorasFuera);
    const subgrupos = horas.slice(1);
    grupo.dataset.comunes = horas[0];
    grupo.dataset.pequenas = media(subgrupos);
    grupo.querySelector('[data-total-comunes]').textContent = formatoHoras.format(horas[0]);
    const resumen = grupo.querySelector('.horas-por-grupo dl');
    let filas = [...resumen.querySelectorAll('[data-fila-subgrupo]')];
    filas.slice(subgrupos.length).forEach(fila => fila.remove());
    subgrupos.forEach((valor, indice) => {
      if (!filas[indice]) {
        const fila = document.createElement('div');
        const nombre = document.createElement('dt');
        const horas = document.createElement('dd');
        horas.append(document.createElement('strong'), ' h/alumno');
        nombre.textContent = `Subgrupo ${indice + 1}`;
        fila.dataset.filaSubgrupo = '';
        fila.append(nombre, horas);
        resumen.append(fila);
        filas[indice] = fila;
      }
      filas[indice].querySelector('strong').textContent = formatoHoras.format(valor);
    });
    grupo.querySelector('[data-aviso-subgrupos]').hidden = !distintos(subgrupos);
    actualizarAsignatura();
  }

  function insertarFila() {
    const indice = Number(total.value);
    tabla.insertAdjacentHTML('beforeend', plantilla.innerHTML.replace(/__prefix__/g, indice));
    total.value = indice + 1;
    return tabla.lastElementChild;
  }

  function aplicarDocencia(subgrupos, filas) {
    const iniciales = Number(grupo.querySelector('[name$="-INITIAL_FORMS"]').value);
    [...tabla.rows].forEach((fila, i) => {
      if (i >= iniciales) fila.remove();
      else {
        fila.querySelector('[name$="-DELETE"]').checked = true;
        fila.hidden = true;
      }
    });
    total.value = iniciales;
    desdoblar.checked = subgrupos > 0;
    numero.value = String(subgrupos || 2);
    for (const datos of filas) {
      const fila = insertarFila();
      fila.querySelector('[data-selector-docente]').value = datos.docente;
      for (const [indice, horas] of Object.entries(datos.horas)) {
        fila.querySelector(`[data-horas-indice="${indice}"]`).value = horas;
      }
    }
    filtrarDocentes();
    actualizarGrupo();
  }

  anadir.addEventListener('click', () => {
    const fila = insertarFila();
    filtrarDocentes();
    actualizarGrupo();
    fila.querySelector('[data-selector-docente]').focus();
  });
  buscador.addEventListener('input', filtrarDocentes);
  desdoblar.addEventListener('change', actualizarGrupo);
  numero.addEventListener('change', actualizarGrupo);
  tabla.addEventListener('input', actualizarGrupo);
  tabla.addEventListener('click', evento => {
    const boton = evento.target.closest('[data-quitar-horas]');
    if (!boton) return;
    const fila = boton.closest('tr');
    fila.querySelector('[name$="-DELETE"]').checked = true;
    fila.hidden = true;
    actualizarGrupo();
    anadir.focus();
  });
  iniciarImportacion(grupo, aplicarDocencia, () => Boolean(tabla.querySelector('tr:not([hidden])')));
  actualizarGrupo();
}

function iniciarImportacion(grupo, aplicarDocencia, tieneFilas) {
  const acciones = grupo.querySelector('[data-importacion-grupo]');
  const menu = acciones.querySelector('details');
  const dialogo = acciones.querySelector('dialog');
  const aplicar = dialogo.querySelector('[data-aplicar-importacion]');
  const abrir = menu.querySelector('[data-elegir-grupo]');
  const estadoGrupo = grupo.querySelector('[data-estado-importacion]');
  const estadoSelector = dialogo.querySelector('[data-estado-selector]');
  const selectores = [...dialogo.querySelectorAll('select[data-nivel]')];
  let revision = 0;

  function mostrarEstado(elemento, mensaje) {
    elemento.textContent = mensaje;
    elemento.hidden = !mensaje;
  }

  async function consultar(parametros) {
    const { url, periodo, codigo } = acciones.dataset;
    const consulta = new URLSearchParams({ periodo, codigo, ...parametros });
    const respuesta = await fetch(`${url}?${consulta}`, { headers: { Accept: 'application/json' } });
    if (!(respuesta.headers.get('Content-Type') || '').includes('application/json')) {
      throw new Error('El grupo ha dejado de estar disponible.');
    }
    const datos = await respuesta.json();
    if (!respuesta.ok) throw new Error(datos.error || 'No se pudo consultar la docencia.');
    return datos;
  }

  function seleccionados() {
    return Object.fromEntries(selectores.filter(selector => selector.value)
      .map(selector => [selector.dataset.nivel, selector.value]));
  }

  function sePuedeImportar() {
    const grupo = selectores[selectores.length - 1];
    return Boolean(grupo.value && grupo.selectedOptions[0].dataset.sinHoras !== 'true');
  }

  async function cargarOpciones(indice) {
    const actual = ++revision;
    for (const selector of selectores.slice(indice)) {
      selector.replaceChildren(new Option('Selecciona una opción', ''));
      selector.disabled = true;
    }
    aplicar.disabled = !sePuedeImportar();
    mostrarEstado(estadoSelector, '');
    const selector = selectores[indice];
    if (!selector) {
      if (!sePuedeImportar()) {
        const curso = selectores[0].selectedOptions[0].textContent;
        mostrarEstado(estadoSelector, `Este grupo de ${curso} no tiene horas guardadas. Si acabas de introducirlas, guarda primero la asignatura de origen.`);
      }
      return;
    }
    if (indice && !selectores[indice - 1].value) return;
    mostrarEstado(estadoSelector, 'Cargando opciones…');
    try {
      const { opciones } = await consultar(seleccionados());
      if (actual !== revision || !dialogo.open) return;
      mostrarEstado(estadoSelector, opciones.length ? '' : 'No hay opciones disponibles para esta selección.');
      for (const [id, etiqueta, tieneHoras] of opciones) {
        const opcion = new Option(etiqueta, id);
        if (tieneHoras === false) opcion.dataset.sinHoras = 'true';
        selector.add(opcion);
      }
      selector.disabled = !opciones.length;
      if (indice === 0 && opciones.some(([id]) => String(id) === acciones.dataset.curso)) {
        selector.value = acciones.dataset.curso;
        await cargarOpciones(1);
      }
    } catch (error) {
      if (actual === revision) mostrarEstado(estadoSelector, error.message);
    }
  }

  async function cargarDocencia(parametros, estado) {
    const actual = ++revision;
    if (tieneFilas() && !window.confirm('La docencia del grupo en el formulario se reemplazará. ¿Quieres continuar?')) return;
    mostrarEstado(estado, 'Cargando docencia…');
    try {
      const { subgrupos, filas } = await consultar(parametros);
      if (actual !== revision) return;
      aplicarDocencia(subgrupos, filas);
      if (dialogo.open) dialogo.close();
      mostrarEstado(estadoGrupo, 'Docencia importada en el formulario. Guarda para aplicar el cambio.');
    } catch (error) {
      if (actual === revision) mostrarEstado(estado, error.message);
    }
  }

  for (const boton of menu.querySelectorAll('[data-origen-grupo]')) {
    boton.addEventListener('click', () => {
      menu.open = false;
      const { curso, titulacion, asignatura } = acciones.dataset;
      cargarDocencia({ curso, titulacion, asignatura, grupo: boton.dataset.origenGrupo }, estadoGrupo);
    });
  }
  abrir.addEventListener('click', () => {
    menu.open = false;
    dialogo.showModal();
    cargarOpciones(0);
  });
  selectores.forEach((selector, i) => selector.addEventListener('change', () => cargarOpciones(i + 1)));
  dialogo.querySelector('[data-cerrar-selector]').addEventListener('click', () => dialogo.close());
  dialogo.addEventListener('close', () => {
    revision += 1;
    menu.querySelector('summary').focus();
  });
  aplicar.addEventListener('click', async () => {
    aplicar.disabled = true;
    await cargarDocencia(seleccionados(), estadoSelector);
    if (dialogo.open) aplicar.disabled = !sePuedeImportar();
  });
  acciones.querySelector('[data-borrar-grupo]').addEventListener('click', () => {
    if (!window.confirm('¿Quieres vaciar las horas y los subgrupos de este grupo? El cambio se aplicará al guardar.')) return;
    revision += 1;
    menu.open = false;
    aplicarDocencia(0, []);
    mostrarEstado(estadoGrupo, 'Docencia vaciada en el formulario. Guarda para aplicar el cambio.');
  });
  document.addEventListener('click', evento => {
    if (menu.open && !menu.contains(evento.target)) menu.open = false;
  });
}
