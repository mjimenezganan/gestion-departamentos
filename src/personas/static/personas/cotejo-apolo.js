{
  const cotejo = document.querySelector('[data-cotejo-apolo]');
  const filtros = cotejo.querySelector('[data-filtros-apolo]');
  const estado = cotejo.querySelector('[data-estado-apolo]');
  const bloque = cotejo.querySelector('[data-ignorar-visibles]');
  const plegar = cotejo.querySelector('[data-plegar-horas]');
  let actualizarGrupos;
  let tokensVisibles = [];
  let ignorandoBloque = false;
  if (filtros) {
    const buscar = filtros.querySelector('[data-buscar-asignatura]');
    const titulacion = filtros.querySelector('[data-filtrar-titulacion]');
    const error = filtros.querySelector('[data-filtrar-error]');
    const aviso = cotejo.querySelector('[data-sin-grupos-filtrados]');
    const ayudas = cotejo.querySelectorAll('[data-ayuda-apolo]');
    const normalizar = texto => texto.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    let espera;
    actualizarGrupos = () => {
      const terminos = normalizar(buscar.value).trim().split(/\s+/);
      const sinMatricula = error.value === filtros.dataset.avisoSinMatricula;
      tokensVisibles = [];
      let visibles = 0;
      for (const fila of cotejo.querySelectorAll('[data-grupo-apolo]')) {
        fila.hidden = Boolean(titulacion.value && fila.dataset.plan !== titulacion.value)
          || Boolean(error.value && fila.dataset.error !== error.value)
          || !terminos.every(termino => normalizar(fila.dataset.busqueda).includes(termino));
        if (fila.hidden) continue;
        visibles += 1;
        const token = sinMatricula && fila.querySelector('[name="accion_apolo"]');
        if (token) tokensVisibles.push(token.value);
      }
      aviso.hidden = Boolean(visibles);
      if (bloque) bloque.querySelector('button').disabled = ignorandoBloque || !tokensVisibles.length;
      for (const ayuda of ayudas) ayuda.hidden = ayuda.dataset.ayudaApolo !== error.value;
    };
    buscar.addEventListener('input', evento => {
      clearTimeout(espera);
      if (!evento.isComposing) espera = setTimeout(actualizarGrupos, 1000);
    });
    buscar.addEventListener('compositionend', () => {
      clearTimeout(espera);
      espera = setTimeout(actualizarGrupos, 1000);
    });
    titulacion.addEventListener('change', actualizarGrupos);
    error.addEventListener('change', actualizarGrupos);
    filtros.hidden = false;
    actualizarGrupos();
  }

  function actualizarPlegado() {
    if (!plegar) return;
    const grupos = [...cotejo.querySelectorAll('[data-horas-apolo]')];
    const todasAbiertas = grupos.length > 0 && grupos.every(grupo => grupo.open);
    const etiqueta = plegar.querySelector('[data-etiqueta-plegado]');
    plegar.setAttribute('aria-expanded', String(todasAbiertas));
    plegar.disabled = !grupos.length;
    etiqueta.textContent = todasAbiertas ? 'Plegar todas' : 'Desplegar todas';
    etiqueta.hidden = !grupos.length;
    cotejo.querySelector('[data-sin-diferencias-horas]').hidden = Boolean(grupos.length);
  }

  if (plegar) {
    plegar.addEventListener('click', () => {
      const abrir = plegar.getAttribute('aria-expanded') !== 'true';
      for (const grupo of cotejo.querySelectorAll('[data-horas-apolo]')) grupo.open = abrir;
      actualizarPlegado();
    });
    cotejo.addEventListener('toggle', evento => {
      if (evento.target.matches('[data-horas-apolo]')) actualizarPlegado();
    }, true);
  }

  cotejo.addEventListener('submit', async evento => {
    const formulario = evento.target;
    if (!formulario.matches('[data-ignorar-apolo], [data-ignorar-visibles]')) return;
    evento.preventDefault();
    const enBloque = formulario === bloque;
    const cuerpo = new FormData(formulario);
    let confirmar = formulario.dataset.confirmacion;
    if (enBloque) {
      actualizarGrupos();
      if (!tokensVisibles.length || ignorandoBloque) return;
      for (const token of tokensVisibles) cuerpo.append('accion_apolo', token);
      confirmar = `¿Quieres ignorar todas las asignaturas sin matrícula que coinciden con los filtros (${tokensVisibles.length})? Se conservarán las horas guardadas.`;
    }
    if (confirmar && !window.confirm(confirmar)) return;
    const boton = formulario.querySelector('button');
    if (enBloque) ignorandoBloque = true;
    boton.disabled = true;
    try {
      const respuesta = await fetch(formulario.action, {
        method: 'POST', body: cuerpo, headers: { Accept: 'application/json' },
      });
      if (!(respuesta.headers.get('Content-Type') || '').includes('application/json')) {
        throw new Error('No se pudo aplicar el cambio. Revisa los permisos y el curso seleccionado.');
      }
      const datos = await respuesta.json();
      if (!respuesta.ok) throw new Error(datos.mensaje);
      const ignoradas = datos.asignaturas_ignoradas || [datos];
      for (const fila of cotejo.querySelectorAll('[data-grupo-apolo], [data-horas-apolo], [data-prevision-apolo]')) {
        if (ignoradas.some(({ titulacion, asignatura }) => fila.dataset.plan === titulacion
            && (!asignatura || fila.dataset.asignatura === asignatura))) fila.remove();
      }
      const sinPrevisiones = cotejo.querySelector('[data-sin-previsiones]');
      if (sinPrevisiones && !cotejo.querySelector('[data-prevision-apolo]')) {
        sinPrevisiones.hidden = false;
        sinPrevisiones.previousElementSibling?.closest('.tabla-scroll')?.remove();
      }
      if (!datos.asignatura && !datos.asignaturas_ignoradas) formulario.remove();
      if (actualizarGrupos) actualizarGrupos();
      actualizarPlegado();
      estado.className = 'aviso';
      estado.textContent = datos.mensaje;
    } catch (error) {
      estado.className = 'aviso aviso-error';
      estado.textContent = error.message;
    } finally {
      estado.hidden = false;
      if (enBloque) {
        ignorandoBloque = false;
        actualizarGrupos();
      } else {
        boton.disabled = false;
      }
    }
  });
}
