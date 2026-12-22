for (const formulario of document.querySelectorAll('form[data-filtros]')) {
  const resultados = document.getElementById(formulario.dataset.filtros);
  const conservar = formulario.dataset.conservar?.split(' ') || [];

  function conservarFiltros(url) {
    const actuales = new URLSearchParams(location.search);
    for (const clave of conservar) {
      if (actuales.has(clave)) url.searchParams.set(clave, actuales.get(clave));
      else url.searchParams.delete(clave);
    }
  }

  let espera;
  let pendiente;

  function cancelar() {
    clearTimeout(espera);
    if (pendiente) pendiente.abort();
    pendiente = null;
    resultados.removeAttribute('aria-busy');
  }

  async function actualizar() {
    cancelar();
    const url = new URL(formulario.action);
    url.search = new URLSearchParams(new FormData(formulario));
    conservarFiltros(url);
    if (url.href === location.href) return;

    const solicitud = new AbortController();
    pendiente = solicitud;
    resultados.setAttribute('aria-busy', 'true');
    try {
      const respuesta = await fetch(url, { signal: solicitud.signal });
      if (solicitud !== pendiente) return;
      if (!respuesta.ok || respuesta.redirected) {
        location.assign(respuesta.redirected ? respuesta.url : url);
        return;
      }
      const html = await respuesta.text();
      if (solicitud !== pendiente) return;
      const pagina = new DOMParser().parseFromString(html, 'text/html');
      const nuevos = pagina.getElementById(resultados.id);
      if (!nuevos) {
        location.assign(url);
        return;
      }
      resultados.replaceChildren(...nuevos.childNodes);
      const idSecundario = formulario.dataset.filtrosSecundario;
      if (idSecundario) {
        const secundaria = document.getElementById(idSecundario);
        const reemplazo = pagina.getElementById(idSecundario);
        if (secundaria && reemplazo) secundaria.replaceChildren(...reemplazo.childNodes);
      }
      for (const enlace of formulario.querySelectorAll('[data-accion-filtrada]')) {
        const destino = new URL(enlace.href);
        destino.search = url.search;
        if (enlace.hasAttribute('data-parametro-alta')) destino.searchParams.set('alta', '1');
        enlace.href = destino;
      }
      const tabla = resultados.matches('.tabla-scroll') ? resultados : resultados.querySelector('.tabla-scroll');
      if (tabla) tabla.scrollTop = 0;
      // La otra tabla puede haber terminado de filtrar durante esta petición.
      if (conservar.length) {
        conservarFiltros(url);
        for (const enlace of document.querySelectorAll('[data-enlace-listado]')) {
          const atributo = enlace.matches('form') ? 'action' : 'href';
          const destino = new URL(enlace[atributo]);
          const editar = destino.searchParams.get('editar');
          destino.search = url.search;
          if (editar) destino.searchParams.set('editar', editar);
          else destino.searchParams.delete('editar');
          enlace[atributo] = destino;
        }
      }
      history.replaceState(history.state, '', url);
    } catch (error) {
      if (solicitud === pendiente) location.assign(url);
    } finally {
      if (solicitud === pendiente) {
        pendiente = null;
        resultados.removeAttribute('aria-busy');
      }
    }
  }

  function esperarBusqueda(evento) {
    if (evento.target.type !== 'search') return;
    cancelar();
    if (!evento.isComposing) espera = setTimeout(actualizar, 1000);
  }

  formulario.addEventListener('input', esperarBusqueda);
  formulario.addEventListener('compositionend', esperarBusqueda);
  formulario.addEventListener('change', (evento) => {
    if (evento.target.tagName === 'SELECT') actualizar();
  });
  formulario.addEventListener('submit', (evento) => {
    evento.preventDefault();
    actualizar();
  });
}

document.addEventListener('click', (evento) => {
  if (evento.defaultPrevented || evento.button !== 0 || evento.ctrlKey || evento.metaKey
      || evento.shiftKey || evento.altKey || window.getSelection()?.toString()) return;
  const destino = evento.target;
  if (destino.closest('a, button, input, select, textarea, label, summary, [contenteditable]')) return;
  destino.closest('tr[data-fila-enlace]')?.querySelector('[data-destino-fila]')?.click();
});
