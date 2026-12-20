"""
The secrets of the fuzz tests: text no message, key or path cfgcast writes holds by chance (a module of its own, so a
test module imports it from here, never from another test module).
"""
from hypothesis import strategies as st

from .apps import SECRET_MARK

#* Printable, and in no message, key or path cfgcast writes.
_CUNEIFORM = st.characters(min_codepoint = 0x12000, max_codepoint = 0x12399)
#* The marker `S3cr3t` and a tail, or one to three cuneiform signs (short ones: what is around a mask must not tell them either).
SECRETS: st.SearchStrategy[str] = st.one_of(
    st.text(_CUNEIFORM, min_size = 1, max_size = 3),
    st.text(st.characters(exclude_categories = ("Cs", "Cc")), max_size = 6).map(lambda tail: SECRET_MARK + tail),
    )
