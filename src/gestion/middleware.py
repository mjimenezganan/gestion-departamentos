MODO_PROFESOR = "modo_profesor"


def aplicar_modo_profesor(request, persona):
    persona._modo_profesor = request.session.get(MODO_PROFESOR) is True and persona.ocupa_cargo_directivo


def permisos_de_sesion(get_response):
    from personas.historial import aplicar_relevos

    def aplicar(request):
        aplicar_relevos()
        if request.session.get(MODO_PROFESOR) is True and request.user.is_authenticated:
            aplicar_modo_profesor(request, request.user)
        return get_response(request)

    return aplicar


def politica_navegador(get_response):
    def aplicar(request):
        response = get_response(request)
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        return response

    return aplicar
