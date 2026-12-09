"""Shared pure-Python constants for split-action and target repair.

Kept dependency-free so `contextual_lexical` can import these sets without
pulling in `lexical.py` (which imports optional runtime dependencies such as
`rapidfuzz.process`).
"""

ACTIONS = {
    'liga','ligue','ligar','acenda','acende','acender','desliga','desligue','desligar','apaga','apague','apagar',
    'abre','abra','abrir','fecha','feche','fechar','trava','trave','trancar','destrava','destrave','destrancar',
    'aumenta','aumente','diminui','diminua','coloca','coloque','ajusta','ajuste','define','defina','muda','mude',
    'qual','quanto','quanta','mostra','mostre','diz','diga','inicia','inicie','para','pare','pausa','pause','retoma','retome'
}

SPLIT_ACTION_VERBS = frozenset(ACTIONS)

# Confusão observada: "desliga" sai do ASR como "desde liga" ("des" vira
# "desde", com um "de" a mais). Não é uma partição por concatenação.
DESDE_LIG_FORMS = {'liga': 'desliga', 'ligar': 'desligar', 'ligue': 'desligue'}

# Artigos espúrios antes de um verbo válido ("a acende a luz").
SPURIOUS_ARTICLES = frozenset({'a', 'o'})

# O que pode preceder o verbo partido no início de um comando.
COMMAND_PREFIXES = frozenset({'nao', 'nunca', 'jamais', 'e', 'ou', 'mas', 'favor'})

# Palavras de alvo genéricas (dispositivo/cômodo) usadas como evidência de
# que o resto da cláusula é um comando e não fala livre.
TARGET_STEMS = frozenset({
    'luz','lampada','luminaria','abajur','lustre','plafon','led','ventilador','tv','televisao',
    'ar','condicionado','porta','janela','portao','cortina','persiana','fechadura','volume',
    'temperatura','quarto','sala','cozinha','escritorio','banheiro','aspirador','robo',
    'cafeteira','geladeira','fogao','forno','chuveiro','torneira','som','musica','alarme',
    'timer','camera','interruptor','tomada','corredor','garagem','varanda','lavanderia',
    'area','quintal','sensor','termostato','umidificador','aquecedor','climatizador',
    'tranca','cadeado','spotify','radio','canal','brilho','cor','cena','rotina','automacao',
})

# Alvos partidos pelo ASR: (primeiro, segundo) -> chave do vocabulário (norm).
# Só "te ve" -> "tv" por agora: é a confusão observada (já listada nas
# acoustic phrases do legacy) e o gating no Decoder impede "ele te vê na
# rua" -> "ele TV". A chave é "tv"; o display canónico "TV" vem do termo.
SPLIT_TARGETS = {('te', 've'): 'tv'}

# Família liga/desliga para o dedup de ações adjacentes no início da cláusula.
ON_OFF_ACTIONS = frozenset({
    'liga','ligue','ligar','desliga','desligue','desligar',
    'acende','acenda','acender','apaga','apague','apagar',
})
