const horario = document.querySelector('[data-horario]');

if (horario) {
  const objetivo = Number(horario.dataset.objetivo);
  const administra = horario.dataset.administracion === 'si';
  const tramos = horario.querySelector('[data-tramos]');
  const plantilla = horario.querySelector('[data-nuevo-tramo]');
  const cantidad = horario.elements['horario-TOTAL_FORMS'];
  const total = horario.querySelector('[data-total-tutorias]');
  const aviso = horario.querySelector('[data-aviso-tutorias]');
  const guardar = horario.querySelector('[data-guardar-tutorias]');
  const anadir = horario.querySelector('[data-anadir-tutoria]');
  const vacio = horario.querySelector('[data-horario-vacio]');

  function minutos(valor) {
    const [hora, minuto] = valor.split(':').map(Number);
    return hora * 60 + minuto;
  }

  function duracion(valor) {
    const horas = Math.floor(valor / 60);
    const resto = valor % 60;
    if (!horas && resto) {
      return `${resto} min`;
    }
    return resto ? `${horas} h ${resto} min` : `${horas} h`;
  }

  function comprobarHorario() {
    const activas = Array.from(tramos.rows).filter(fila => !fila.hidden);
    const horas = [];
    let incompleto = false;
    for (const fila of activas) {
      const dia = fila.querySelector('[name$="-dia"]').value;
      const inicio = minutos(fila.querySelector('[name$="-inicio"]').value);
      const fin = minutos(fila.querySelector('[name$="-fin"]').value);
      if (!dia || !(fin > inicio)) {
        incompleto = true;
      }
      if (dia && fin > inicio) {
        horas.push({dia: Number(dia), inicio, fin});
      }
    }

    horas.sort((a, b) => a.dia - b.dia || a.inicio - b.inicio);
    const solapado = horas.some((sesion, indice) => {
      const anterior = horas[indice - 1];
      return anterior && anterior.dia === sesion.dia && anterior.fin > sesion.inicio;
    });
    const suma = horas.reduce((valor, sesion) => valor + sesion.fin - sesion.inicio, 0);
    const coincide = suma === objetivo;
    total.textContent = duracion(suma);
    vacio.hidden = activas.length > 0;
    guardar.disabled = incompleto || solapado || (!administra && !coincide);

    if (incompleto) {
      aviso.textContent = 'Completa el día y las horas de cada tutoría. La hora de fin debe ser posterior a la de inicio.';
    } else if (solapado) {
      aviso.textContent = 'Hay tutorías que se solapan. Revisa los horarios de ese día.';
    } else if (coincide) {
      aviso.textContent = 'El horario cumple las horas previstas.';
    } else if (administra) {
      aviso.textContent = 'El horario difiere de las horas previstas. Puedes guardarlo igualmente.';
    } else if (suma < objetivo) {
      aviso.textContent = `Faltan ${duracion(objetivo - suma)} para completar el horario.`;
    } else {
      aviso.textContent = `El horario supera en ${duracion(suma - objetivo)} las horas previstas.`;
    }
  }

  function quitarFila(fila) {
    fila.querySelector('[name$="-DELETE"]').checked = true;
    fila.hidden = true;
    for (const control of fila.querySelectorAll('input:not([name$="-DELETE"]), select')) {
      control.disabled = true;
    }
  }

  anadir.addEventListener('click', () => {
    const indice = Number(cantidad.value);
    tramos.insertAdjacentHTML('beforeend', plantilla.innerHTML.replace(/__prefix__/g, indice));
    cantidad.value = indice + 1;
    tramos.lastElementChild.querySelector('select').focus();
    comprobarHorario();
  });
  tramos.addEventListener('click', evento => {
    const boton = evento.target.closest('[data-quitar-tutoria]');
    if (boton) {
      quitarFila(boton.closest('[data-tramo]'));
      anadir.focus();
      comprobarHorario();
    }
  });
  tramos.addEventListener('input', comprobarHorario);
  tramos.addEventListener('change', comprobarHorario);
  for (const retirada of tramos.querySelectorAll('[name$="-DELETE"]:checked')) {
    quitarFila(retirada.closest('[data-tramo]'));
  }
  comprobarHorario();
}
