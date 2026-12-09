"""Text made comparable, from rr/text.

The canonical and the comparison forms, sentences, numbers by value, and
names. The rules are the C++'s, stated in native/src/text/include/rr/text/.
"""

from __future__ import annotations

from alfred_native._native import NumberForm, NumberMention, Span, fold, names, nfc, numbers, sentences

__all__ = ["NumberForm", "NumberMention", "Span", "fold", "names", "nfc", "numbers", "sentences"]
