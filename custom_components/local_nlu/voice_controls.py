"""Local dialogue/output controls; never resolve another room or media device."""
import re

from .contextual_protocol import normalize

_CANCEL = ('cancela', 'cancela isso', 'cancelar', 'para', 'pare', 'deixa pra la',
           'deixa para la', 'esquece', 'nada', 'nao faz nada', 'nao faca nada')
# Verbos que cancelam a execução em curso assim que aparecem na transcrição,
# mesmo no meio da frase (ex.: a TV está tocando e o usuário diz "cancela"
# no meio de outras palavras). "cancel" é a forma que o ASR às vezes emite
# em vez de "cancela"/"cancelar" (o corretor STT também a normaliza).
_MID_CANCEL = ('cancela', 'cancelar', 'cancel')
# "para"/"pare" continuam só no fim da frase: "para" no meio costuma ser
# preposição ("liga a luz para mim") e "para o timer" é um cancelamento
# com escopo (do timer), não um cancelamento global.
# Substantivos que dão escopo a "cancela": "cancela o timer" cancela o
# timer (gramática NLU), não a execução em curso.
_SCOPED_CANCEL_TARGETS = frozenset({
    'timer', 'temporizador', 'alarme', 'despertador', 'lembrete', 'limpeza',
    'agendamento', 'aviso', 'rotina',
})
_ARTICLES = frozenset({'o', 'a', 'os', 'as', 'um', 'uma', 'esse', 'essa', 'este', 'esta'})
_NEGATIONS = frozenset({'nao', 'nunca', 'jamais'})
# "abre/fecha a cancela": "cancela" é o portão (substantivo), não o verbo.
_GATE_VERBS = frozenset({'abre', 'abrir', 'fecha', 'fechar'})


def cancellation(text):
    text = normalize(text)
    if text in _CANCEL:
        return True
    tokens = text.split(' ')
    for i, token in enumerate(tokens):
        if token not in _MID_CANCEL:
            continue
        start = max(0, i - 8)
        for j in range(i - 1, start - 1, -1):
            if tokens[j] in {'e', 'mas', 'porem'}:
                start = j + 1
                break
        prefix = tokens[start:i]
        # "não cancela" é negação ("não cancele"), não um pedido de cancelamento.
        if any(t in _NEGATIONS for t in prefix):
            continue
        # "abre/fecha a cancela": a cancela (portão) é o alvo do comando.
        if (i and tokens[i - 1] in {'a', 'uma', 'minha', 'sua', 'nossa', 'essa', 'esta', 'aquela'}) or (
                any(t in _GATE_VERBS for t in prefix) and any(t in {'a', 'uma'} for t in prefix)):
            continue
        # "cancela o timer/alarme/...": cancelamento com escopo, resolvido
        # pela gramática NLU em vez de abortar a execução em curso.
        j = i + 1
        while j < len(tokens) and tokens[j] in _ARTICLES:
            j += 1
        if j < len(tokens) and tokens[j] in _SCOPED_CANCEL_TARGETS:
            continue
        return True
    # "cancela isso" não entra aqui: o token "cancela" já é detectado acima,
    # com as proteções de negação, portão e escopo. Sem isso, "não cancela
    # isso" cancelaria pelo sufixo, furando a proteção de negação.
    return any(text.endswith(' ' + phrase) for phrase in _CANCEL
               if phrase not in _MID_CANCEL and phrase != 'cancela isso')
_DIGITS = dict(zip(('zero', 'um', 'dois', 'tres', 'quatro', 'cinco', 'seis', 'sete',
                   'oito', 'nove', 'dez'), range(11)))
_DIGITS.update(uma=1, duas=2, onze=11, doze=12, treze=13, quatorze=14, catorze=14,
               quinze=15, dezesseis=16, dezessete=17, dezoito=18, dezenove=19,
               vinte=20, trinta=30, quarenta=40, cinquenta=50, sessenta=60,
               setenta=70, oitenta=80, noventa=90, cem=100)


def volume(text):
    """Return (recognized, percent). A bare numeric value uses the 0–10 scale."""
    invalid_number = bool(re.search(r'[+-]\s*\d|\d[.,]\d', text))
    text = normalize(text.replace('%', ' por cento '))
    match = re.fullmatch(
        r'(?:(?:coloca|coloque|ajusta|ajuste|bota|deixa) (?:o )?)?'
        r'(?:seu )?volume(?: (?:daqui|aqui))?(?: (?:em|para|no))? (.+)', text)
    if match is None:
        return False, None
    if invalid_number:
        return True, None
    raw = match[1]
    percent = raw.endswith(' por cento')
    raw = raw.removesuffix(' por cento')
    if raw.isascii() and raw.isdigit():
        value = int(raw)
    elif raw in _DIGITS:
        value = _DIGITS[raw]
    elif ' e ' in raw:
        tens, units = raw.split(' e ', 1)
        value = _DIGITS.get(tens, -1000) + _DIGITS.get(units, -1000)
        if _DIGITS.get(tens, 0) not in range(20, 100, 10) or _DIGITS.get(units, 0) not in range(1, 10):
            value = -1
    else:
        # Explicit targets, e.g. "volume da TV", belong to the normal grammar.
        return False, None
    if not 0 <= value <= (100 if percent else 10):
        return True, None
    return True, value if percent else value * 10


def output_problem(hass, target, action='volume', user=None):
    """Explain why a configured output cannot satisfy this request."""
    from homeassistant.helpers import entity_registry
    from .contextual_catalog import exposed
    from .capabilities import capabilities
    if not isinstance(target, str) or not target.startswith('media_player.'):
        return 'voice_output_unavailable'
    entry = entity_registry.async_get(hass).entities.get(target)
    state = hass.states.get(target)
    if state is None or state.state in ('unknown', 'unavailable') or entry is not None and getattr(entry, 'disabled_by', None) is not None:
        return 'voice_output_unavailable'
    if not exposed(hass, entry, target):
        return 'voice_output_not_exposed'
    if user is not None and not user.is_admin and any(user.permissions.check_entity(target, policy) is not True for policy in ('read', 'control')):
        return 'voice_output_permission'
    if action not in capabilities(hass, target, state):
        return 'voice_output_no_volume' if action == 'volume' else 'voice_output_no_stop'
    return None


def select_origin_player(hass, user_input, snapshot, action, options=None, user=None):
    """Resolve satellite/device equivalents, preserving explicit output precedence."""
    from homeassistant.helpers import entity_registry
    registry = entity_registry.async_get(hass)
    bindings = (options or {}).get('voice_output_bindings', {})
    if type(bindings) is not dict or len(bindings) > 128:
        return None, 'voice_output_invalid_bindings'
    satellite_id = getattr(user_input, 'satellite_id', None)
    satellite = registry.entities.get(satellite_id) if isinstance(satellite_id, str) else None
    if satellite_id is not None:
        if (satellite is None or not satellite_id.startswith('assist_satellite.')
                or getattr(satellite, 'disabled_by', None) is not None):
            return None, 'voice_output_invalid_origin'
        device_id = getattr(satellite, 'device_id', None)
    else:
        device_id = getattr(user_input, 'device_id', None)
    configured = False
    target = None
    for kind, origin in (('satellite', satellite_id), ('device', device_id)):
        if origin is not None and kind + ':' + origin in bindings:
            target = bindings[kind + ':' + origin]
            configured = True
            break
    if not configured and device_id and satellite_id is None:
        # Some Assist transports send only the device ID, others only the satellite.
        targets = {target for key, target in bindings.items() if isinstance(key, str)
                   and key.startswith('satellite:') and isinstance(target, str)
                   and (entry := registry.entities.get(key.removeprefix('satellite:'))) is not None
                   and getattr(entry, 'disabled_by', None) is None
                   and getattr(entry, 'device_id', None) == device_id}
        if len(targets) > 1:
            return None, 'voice_output_ambiguous_binding'
        if targets:
            configured, target = True, targets.pop()
    if configured:
        problem = output_problem(hass, target, action, user)
        if problem:
            return None, problem
        selected = next((key for key, row in snapshot.by_id.items()
                         if row['entity_id'] == target and row['domain'] == 'media_player'
                         and action in row['actions']), None)
        return selected, None if selected else 'voice_output_permission'
    if not device_id:
        return None, 'voice_output_missing_origin'
    found = []
    for key, row in snapshot.by_id.items():
        entry = registry.entities.get(row['entity_id'])
        if (row['domain'] == 'media_player' and action in row['actions']
                and entry is not None and getattr(entry, 'device_id', None) == device_id):
            found.append(key)
    return (found[0], None) if len(found) == 1 else (None, 'voice_output_ambiguous' if found else 'voice_output_not_found')


def origin_player(hass, user_input, snapshot, action, options=None):
    return select_origin_player(hass, user_input, snapshot, action, options)[0]
