use unicode_normalization::{UnicodeNormalization, char::is_combining_mark};

pub(crate) fn normalize(input: &str) -> String {
    let mut expanded = String::with_capacity(input.len());
    for character in input
        .nfd()
        .filter(|character| !is_combining_mark(*character))
    {
        if character == '%' {
            expanded.push_str(" por cento ");
        } else if character.is_alphanumeric() {
            for lower in character.to_lowercase() {
                expanded.push(lower);
            }
        } else {
            expanded.push(' ');
        }
    }
    rejoin_split_verbs(&expanded.split_whitespace().collect::<Vec<_>>().join(" "))
}

/// Command verbs the STT often breaks apart ("desliga" heard as
/// "desde liga"). The split pair is not valid Portuguese on its own
/// ("desde" needs "que" before a verb), so rejoining it cannot change
/// the meaning of a well-formed utterance.
fn split_verb_rejoin(first: &str, second: &str) -> Option<&'static str> {
    match (first, second) {
        ("desde" | "des", "liga") => Some("desliga"),
        ("desde" | "des", "ligue") => Some("desligue"),
        _ => None,
    }
}

/// Rejoin split command verbs in normalized (single-space, lowercase)
/// text. Pure function over words, so it stays aligned with the
/// normalization used by every interpretation route (v1/v2/v3 directly,
/// v4 through `slots::normalize`).
#[must_use]
pub(crate) fn rejoin_split_verbs(text: &str) -> String {
    let words: Vec<&str> = text.split(' ').collect();
    let mut out = String::with_capacity(text.len());
    let mut index = 0_usize;
    while index < words.len() {
        if index + 1 < words.len()
            && let Some(joined) = split_verb_rejoin(words[index], words[index + 1])
        {
            if !out.is_empty() {
                out.push(' ');
            }
            out.push_str(joined);
            index += 2;
            continue;
        }
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(words[index]);
        index += 1;
    }
    out
}

pub(crate) fn strip_article(value: &str) -> &str {
    for article in ["a ", "as ", "o ", "os ", "uma ", "um "] {
        if let Some(rest) = value.strip_prefix(article) {
            return rest;
        }
    }
    value
}

pub(crate) fn strip_preposition(value: &str) -> Option<&str> {
    for preposition in [
        "das ", "dos ", "nas ", "nos ", "da ", "de ", "do ", "na ", "no ",
    ] {
        if let Some(rest) = value.strip_prefix(preposition) {
            return Some(rest);
        }
    }
    None
}

pub(crate) const AREA_PREPOSITIONS: &[&str] = &[
    "das ", "dos ", "nas ", "nos ", "da ", "de ", "do ", "na ", "no ",
];

/// Normalize exactly like [`normalize`] and map every normalized byte back
/// to the source byte it came from, so parsed ranges translate to original
/// UTF-8 spans without inventing text.
pub(crate) fn normalize_with_spans(input: &str) -> (String, Vec<usize>) {
    let mut expanded: Vec<u8> = Vec::with_capacity(input.len());
    let mut sources: Vec<usize> = Vec::with_capacity(input.len());
    let mut push = |bytes: &[u8], source: usize| {
        expanded.extend_from_slice(bytes);
        sources.extend(std::iter::repeat_n(source, bytes.len()));
    };
    for (byte_index, character) in input.char_indices() {
        for decomposed in character.nfd() {
            if is_combining_mark(decomposed) {
                continue;
            }
            if decomposed == '%' {
                push(b" por cento ", byte_index);
            } else if decomposed.is_alphanumeric() {
                for lower in decomposed.to_lowercase() {
                    let mut encoded = [0_u8; 4];
                    let bytes = lower.encode_utf8(&mut encoded).as_bytes().to_vec();
                    push(&bytes, byte_index);
                }
            } else {
                push(b" ", byte_index);
            }
        }
    }
    let mut text: Vec<u8> = Vec::new();
    let mut map: Vec<usize> = Vec::new();
    let mut index = 0_usize;
    let mut first_word = true;
    while index < expanded.len() {
        let gap_start = index;
        while index < expanded.len() && expanded[index] == b' ' {
            index += 1;
        }
        let word_start = index;
        while index < expanded.len() && expanded[index] != b' ' {
            index += 1;
        }
        if word_start == index {
            break;
        }
        if !first_word {
            text.push(b' ');
            map.push(sources[gap_start]);
        }
        first_word = false;
        text.extend_from_slice(&expanded[word_start..index]);
        map.extend_from_slice(&sources[word_start..index]);
    }
    let mut text = String::from_utf8(text).expect("normalized pieces are valid UTF-8");
    debug_assert_eq!(text.len(), map.len());
    rejoin_split_verbs_spanned(&mut text, &mut map);
    debug_assert_eq!(text.len(), map.len());
    (text, map)
}

/// Same rejoin as [`rejoin_split_verbs`], applied to spanned
/// normalization. A split pair ("desde", "liga") becomes the single
/// word "desliga": the "de" tail of "desde" and the space between the
/// words are dropped, and the surviving bytes keep their original
/// source positions, so the merged word spans the original
/// "desde liga" (including the space between them) — the correct
/// source range for the verb.
fn rejoin_split_verbs_spanned(text: &mut String, map: &mut Vec<usize>) {
    let mut words: Vec<(usize, usize)> = Vec::new();
    let mut start = 0_usize;
    for (index, byte) in text.bytes().enumerate() {
        if byte == b' ' {
            words.push((start, index));
            start = index + 1;
        }
    }
    words.push((start, text.len()));
    let mut new_text = String::with_capacity(text.len());
    let mut new_map: Vec<usize> = Vec::with_capacity(map.len());
    let mut index = 0_usize;
    while index < words.len() {
        let (word_start, word_end) = words[index];
        if index > 0 {
            // The single space separating this word from the previous
            // one keeps the source of the original gap.
            new_text.push(' ');
            new_map.push(map[word_start - 1]);
        }
        if index + 1 < words.len() {
            let (next_start, next_end) = words[index + 1];
            if split_verb_rejoin(&text[word_start..word_end], &text[next_start..next_end]).is_some()
            {
                // "des" + second word: "desde liga" -> "desliga".
                new_text.push_str(&text[word_start..word_start + 3]);
                new_map.extend_from_slice(&map[word_start..word_start + 3]);
                new_text.push_str(&text[next_start..next_end]);
                new_map.extend_from_slice(&map[next_start..next_end]);
                index += 2;
                continue;
            }
        }
        new_text.push_str(&text[word_start..word_end]);
        new_map.extend_from_slice(&map[word_start..word_end]);
        index += 1;
    }
    *text = new_text;
    *map = new_map;
}

#[cfg(test)]
mod tests {
    use super::{normalize, normalize_with_spans, rejoin_split_verbs};

    #[test]
    fn rejoins_split_turn_off_verbs() {
        assert_eq!(rejoin_split_verbs("desde liga a luz"), "desliga a luz");
        assert_eq!(rejoin_split_verbs("desde ligue a luz"), "desligue a luz");
        assert_eq!(rejoin_split_verbs("des liga a luz"), "desliga a luz");
        assert_eq!(
            rejoin_split_verbs("des ligue o ventilador"),
            "desligue o ventilador"
        );
        assert_eq!(
            rejoin_split_verbs("apague a luz da sala e desde liga a do quarto"),
            "apague a luz da sala e desliga a do quarto"
        );
    }

    #[test]
    fn rejoin_leaves_well_formed_text_alone() {
        assert_eq!(rejoin_split_verbs("desliga a luz"), "desliga a luz");
        assert_eq!(
            rejoin_split_verbs("liga a luz desde ontem"),
            "liga a luz desde ontem"
        );
        assert_eq!(
            rejoin_split_verbs("a luz liga desde que chegou"),
            "a luz liga desde que chegou"
        );
        assert_eq!(rejoin_split_verbs(""), "");
    }

    #[test]
    fn split_verbs_rejoin_in_plain_normalization() {
        assert_eq!(
            normalize("Desde liga a luz da sala."),
            "desliga a luz da sala"
        );
        assert_eq!(normalize("DES LIGA O VENTILADOR"), "desliga o ventilador");
    }

    #[test]
    fn split_verbs_rejoin_keeps_spans_aligned() {
        let input = "Desde liga a luz da sala.";
        let (text, map) = normalize_with_spans(input);
        assert_eq!(text, "desliga a luz da sala");
        assert_eq!(text.len(), map.len());
        assert!(map.windows(2).all(|pair| pair[0] <= pair[1]));
        let start = text.find("desliga").expect("verb");
        let end = start + "desliga".len();
        let original_start = map[start];
        let original_end = map.get(end).copied().unwrap_or(input.len());
        assert_eq!(&input[original_start..original_end], "Desde liga");
    }

    #[test]
    fn removes_case_diacritics_and_punctuation() {
        assert_eq!(
            normalize("  DESLIGUE o Ventilador em 25%!  "),
            "desligue o ventilador em 25 por cento"
        );
    }

    #[test]
    fn spanned_normalization_matches_plain_normalization() {
        let inputs = [
            "",
            "   ",
            "Acenda a luz da sala e do quarto.",
            "  DESLIGUE o Ventilador em 25%!  ",
            "Ligue a lâmpada da sala.",
            "Acenda a cafeteira ☕.",
            "eße Ångström 100% a  b   c",
            "日本語テスト ABC",
        ];
        for input in inputs {
            let (text, map) = normalize_with_spans(input);
            assert_eq!(text, normalize(input), "text for {input:?}");
            assert_eq!(text.len(), map.len(), "map for {input:?}");
            assert!(
                map.windows(2).all(|pair| pair[0] <= pair[1]),
                "monotone for {input:?}"
            );
            for source in &map {
                assert!(input.is_char_boundary(*source), "boundary for {input:?}");
            }
        }
    }

    #[test]
    fn spanned_ranges_round_trip_to_original_slices() {
        let input = "Acenda o abajur da cozinha ☕.";
        let (text, map) = normalize_with_spans(input);
        assert_eq!(text, "acenda o abajur da cozinha");
        let start = text.find("abajur").expect("needle");
        let end = start + "abajur".len();
        let original_start = map[start];
        let original_end = map.get(end).copied().unwrap_or(input.len());
        assert_eq!(&input[original_start..original_end], "abajur");
    }
}
