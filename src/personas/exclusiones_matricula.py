# Exclusiones acordadas para los grupos identificados en el catálogo de referencia.
EXCLUSIONES_POR_PLAN = {
    "05BJ": {"M1972"},
    "10AZ": {"U"},
}


def excluir_grupos_iniciales(imparticion, plan):
    cambiada = False
    for grupos in imparticion.values():
        for grupo in grupos:
            if not isinstance(grupo, dict) or "excluido" in grupo:
                continue
            codigo = (grupo.get("codigo_grupo") or "").strip().upper()
            descripcion = (grupo.get("nombre_grupo") or "").casefold()
            practicas = codigo in {"P1", "P1S", "P2S"} and ("prácticas" in descripcion or "practicas" in descripcion)
            if practicas or codigo in {"CFMASTER", "MUIA-1S", "INICIO"} or codigo in EXCLUSIONES_POR_PLAN.get(plan, ()):
                grupo["excluido"] = True
                cambiada = True
    return cambiada
