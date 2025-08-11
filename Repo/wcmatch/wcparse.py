"""
Wild Card Match - Fixed Implementation

This module provides the complete fixed implementation for wcmatch with proper
PATHNAME flag support and character escape handling.
"""
from __future__ import unicode_literals
import os as _os
import re as _re
import functools as _functools
import unicodedata
import sys

# ============================================================================
# Constants and Flags
# ============================================================================

_OCTAL = frozenset(('0', '1', '2', '3', '4', '5', '6', '7'))
_STANDARD_ESCAPES = frozenset(('a', 'b', 'f', 'n', 'r', 't', 'v'))
_CHAR_ESCAPES = frozenset(('x',))
_UCHAR_ESCAPES = frozenset(('u', 'U'))
_SET_OPERATORS = frozenset(('&', '~', '|'))
_WILDCARD_CHARS = frozenset(('-', '[', ']', '*', '?', '|'))
_HEX = frozenset(('a', 'b', 'c', 'd', 'e', 'f', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9'))

# Platform detection
PY36 = (3, 6) <= sys.version_info
_CASE_FS = os.path.normcase('A') != os.path.normcase('a')

# Flags
FORCECASE = 0x0001
IGNORECASE = 0x0002
RAWSTRING = 0x0004
ESCAPES = 0x0008
NOEXTRA = 0x0010
PATHNAME = 0x0020

FLAG_MASK = 0x3F
_CASE_FLAGS = FORCECASE | IGNORECASE

# Shortcuts
F = FORCECASE
I = IGNORECASE
R = RAWSTRING
E = ESCAPES
N = NOEXTRA
P = PATHNAME

# ============================================================================
# Utility Classes
# ============================================================================

class PathNameException(Exception):
    """Path name exception."""
    pass


class StringIter(object):
    """String iterator with lookahead."""

    def __init__(self, string):
        """Initialize."""
        self._string = string
        self._index = 0

    def __iter__(self):
        """Iterate."""
        return self

    def __next__(self):
        """Python 3 iterator compatible next."""
        return self.iternext()

    @property
    def index(self):
        """Get current index."""
        return self._index

    def previous(self):
        """Get previous char."""
        return self._string[self._index - 1]

    def rewind(self, count):
        """Rewind index."""
        if count > self._index:
            raise ValueError("Can't rewind past beginning!")
        self._index -= count

    def iternext(self):
        """Iterate through characters of the string."""
        try:
            char = self._string[self._index]
            self._index += 1
        except IndexError:
            raise StopIteration
        return char


class Immutable(object):
    """Immutable object."""

    __slots__ = tuple()

    def __init__(self, **kwargs):
        """Initialize."""
        for k, v in kwargs.items():
            super(Immutable, self).__setattr__(k, v)

    def __setattr__(self, name, value):
        """Prevent mutability."""
        raise AttributeError('Class is immutable!')


class WcMatch(Immutable):
    """File name match object."""

    __slots__ = ("_include", "_exclude", "_hash")

    def __init__(self, include, exclude=None):
        """Initialization."""
        super(WcMatch, self).__init__(
            _include=include,
            _exclude=exclude,
            _hash=hash((type(self), type(include), include, type(exclude), exclude))
        )

    def __hash__(self):
        """Hash."""
        return self._hash

    def __eq__(self, other):
        """Equal."""
        return (
            isinstance(other, WcMatch) and
            self._include == other._include and
            self._exclude == other._exclude
        )

    def __ne__(self, other):
        """Not equal."""
        return (
            not isinstance(other, WcMatch) or
            self._include != other._include or
            self._exclude != other._exclude
        )

    def match(self, filename):
        """Match filename."""
        valid = self._include.fullmatch(filename) is not None
        if valid and self._exclude is not None and self._exclude.fullmatch(filename) is not None:
            valid = False
        return valid


# ============================================================================
# Parser Implementation
# ============================================================================

def _is_case_sensitive():
    """Check if case sensitive."""
    return _CASE_FS


def _get_case(flags):
    """Parse flags for case sensitivity settings."""
    if not bool(flags & _CASE_FLAGS):
        case_sensitive = _is_case_sensitive()
    elif flags & FORCECASE and flags & IGNORECASE:
        raise ValueError("Cannot use FORCECASE and IGNORECASE flags together!")
    elif flags & FORCECASE:
        case_sensitive = True
    else:
        case_sensitive = False
    return case_sensitive


class Parser(object):
    """Parse the wildcard pattern."""

    def __init__(self, pattern, flags):
        """Initialize."""
        self.pattern = pattern
        if isinstance(pattern, bytes):
            self.is_bytes = True
        else:
            self.is_bytes = False
        self.string_escapes = bool(flags & RAWSTRING)
        self.escape_chars = bool(flags & ESCAPES)
        self.extra = not bool(flags & NOEXTRA)
        self.pathname = bool(flags & PATHNAME)
        self.case_sensitive = _get_case(flags)

        # Set platform-specific values
        if not _is_case_sensitive():  # Windows
            self.norm_slash = '\\\\'
            self.slash_val = (ord('/'), ord('\\\\'))
            self.seq_path = r'(?<![\/\\\\])'
            self.path_sep = r'[/\\\\]'
        else:  # Unix
            self.norm_slash = '/'
            self.slash_val = (ord('/'),)
            self.seq_path = r'(?<![\/])'
            self.path_sep = '/'

        self.bslash_abort = self.pathname
        self.star = r'.*'

    def _sequence(self, i):
        """Handle fnmatch character group."""
        result = ['[']

        c = next(i)
        if c == '!':
            # Handle negate char
            result.append('^')
            c = next(i)
        if c == '^':
            # Escape regular expression negate character
            result.append('\\\\' + c)
            c = next(i)
        if c in ('-', '['):
            # Escape opening bracket or hyphen
            result.append('\\\\' + c)
            c = next(i)
        elif c == ']':
            # Handle closing as first character
            result.append(c)
            c = next(i)

        end_stored = False
        escape_hypen = -1
        while c != ']':
            if c == '-':
                if i.index - 1 > escape_hypen:
                    # Found a range delimiter
                    result.append(c)
                    escape_hypen = i.index + 1
                else:
                    result.append('\\\\' + c)
            elif c == '\\\\':
                # Handle escapes
                subindex = i.index
                try:
                    result.append(self._references(i, True))
                    if not self.escape_chars and i.previous() == ']':
                        if self.pathname:
                            result.append(self.seq_path)
                        end_stored = True
                        break
                except PathNameException:
                    raise StopIteration
                except StopIteration:
                    i.rewind(i.index - subindex)
                    result.append(r'\\\\')
            elif c == '/':
                if self.pathname:
                    raise StopIteration
                result.append(_re.escape(self.norm_slash))
            elif c in _SET_OPERATORS:
                # Escape &, |, and ~ to avoid &&, ||, and ~~
                result.append('\\\\' + c)
            else:
                # Anything else
                result.append(c)
            c = next(i)

        if not end_stored:
            result.append(']')
            if self.pathname:
                result.append(self.seq_path)

        return ''.join(result)

    def _convert_value(self, value, sequence=True):
        """Convert char value."""
        if sequence or not self.pathname or value not in self.slash_val:
            return '\\\\%03o' % value if value <= 0xFF else chr(value)
        else:
            return ('[%s]' % _re.escape(chr(value))) + self.seq_path

    def _get_unicode_name(self, index, i):
        """Get Unicode name."""
        try:
            c = next(i)
            if c != '{':
                raise SyntaxError("Missing '{' in named Unicode character format at position %d!" % (i.index - 1))
            name = []
            c = next(i)
            while c != '}':
                name.append(c)
                c = next(i)
        except StopIteration:
            raise SyntaxError('Incomplete named Unicode character at position %d!' % (index - 1))

        if not name:
            raise SyntaxError('Empty named Unicode character at position %d!' % (index - 1))

        nval = ord(unicodedata.lookup(''.join(name)))
        return nval

    def _get_wide_unicode(self, i):
        """Get wide Unicode."""
        value = []
        for x in range(3):
            c = next(i)
            if c == '0':
                value.append(c)
            else:
                raise SyntaxError('Invalid wide Unicode character at %d!' % (i.index - 1))

        c = next(i)
        if c in ('0', '1'):
            value.append(c)
        else:
            raise SyntaxError('Invalid wide Unicode character at %d!' % (i.index - 1))

        for x in range(4):
            c = next(i)
            if c.lower() in _HEX:
                value.append(c)
            else:
                raise SyntaxError('Invalid wide Unicode character at %d!' % (i.index - 1))
        return int(''.join(value), 16)

    def _get_narrow_unicode(self, i):
        """Get narrow Unicode."""
        value = []
        for x in range(4):
            c = next(i)
            if c.lower() in _HEX:
                value.append(c)
            else:
                raise SyntaxError('Invalid Unicode character at %d!' % (i.index - 1))
        return int(''.join(value), 16)

    def _get_unicode(self, i, wide=False):
        """Parse Unicode."""
        return self._get_wide_unicode(i) if wide else self._get_narrow_unicode(i)

    def _get_byte(self, i):
        """Get byte."""
        value = []
        for x in range(2):
            c = next(i)
            if c.lower() in _HEX:
                value.append(c)
            else:
                raise SyntaxError('Invalid byte character at %d!' % (i.index - 1))
        return int(''.join(value), 16)

    def _get_octal(self, c, i):
        """Get octal value."""
        digit = [c]
        try:
            for x in range(2):
                c = next(i)
                if c in _OCTAL:
                    digit.append(c)
                else:
                    i.rewind(1)
                    break
        except StopIteration:
            pass
        value = int(''.join(digit), 8)
        if value > 0xFF and self.is_bytes:
            raise ValueError("octal escape value outside of range 0-0o377!")
        return value

    def _references(self, i, sequence=False):
        """Handle references."""
        index = i.index
        value = ''
        c = next(i)
        if c == '\\\\':
            # \\\\
            if sequence and self.bslash_abort:
                raise PathNameException
            value = r'\\\\'
            if not self.string_escapes and not self.escape_chars:
                i.rewind(1)
        elif c == '/':
            # \\/
            if sequence and self.pathname:
                raise PathNameException
            elif self.pathname:
                # In pathname mode, \\/ should be an escaped forward slash
                value = '\\\\/'
            elif self.escape_chars or self.string_escapes:
                c = self.norm_slash
                value = _re.escape(c)
            else:
                # Not escaping, treat as literal \\/
                value = r'\\\\'
                i.rewind(1)
        elif self.escape_chars:
            # \\a, \\b, \\c, etc.
            value = _re.escape(c)
        elif c in _SET_OPERATORS or c in _WILDCARD_CHARS:
            # \\?, \\&, \\[, etc
            if sequence and self.bslash_abort:
                raise PathNameException
            value = r'\\\\'
            i.rewind(1)
        elif self.string_escapes:
            # Handle character notations in raw string mode
            if c in _STANDARD_ESCAPES:
                # Standard escapes like \\n, \\t, etc.
                # In raw string mode, these should be preserved as escape sequences
                value = '\\\\' + c
            elif c in _CHAR_ESCAPES:
                # \\x hex escape
                try:
                    value = self._convert_value(self._get_byte(i), sequence)
                except (StopIteration, SyntaxError):
                    i.rewind(i.index - index - 1)
                    value = r'\\\\' + c
            elif c in _UCHAR_ESCAPES:
                # \\u and \\U unicode escapes
                try:
                    wide = c == 'U'
                    value = self._convert_value(self._get_unicode(i, wide), sequence)
                except (StopIteration, SyntaxError):
                    i.rewind(i.index - index - 1)
                    value = r'\\\\' + c
            elif c == 'N':
                # \\N{name} unicode name
                try:
                    value = self._convert_value(self._get_unicode_name(index, i), sequence)
                except (StopIteration, SyntaxError) as e:
                    # Re-raise all SyntaxErrors from \\N processing
                    if isinstance(e, SyntaxError):
                        raise
                    i.rewind(i.index - index - 1)
                    value = r'\\\\' + c
            elif c in _OCTAL:
                # Octal escape
                value = self._convert_value(self._get_octal(c, i), sequence)
            else:
                value = r'\\\\' + c
        else:
            # Anything else
            if sequence and self.bslash_abort:
                raise PathNameException
            value = r'\\\\' + c
        return value

    def _handle_star(self, i, directory_start=False):
        """Handle star."""
        if self.pathname:
            try:
                index = i.index
                c = next(i)
                if c == '*':
                    # Found **
                    try:
                        c = next(i)
                        if c == '/' or (c == '\\\\' and not _is_case_sensitive()):
                            # **/ or **\\ on Windows - match zero or more path segments
                            if self.is_bytes:
                                return ('(?:(?:.*' + self.path_sep.encode('latin-1').decode('latin-1') + ')|)').encode('latin-1')
                            else:
                                return '(?:(?:.*' + self.path_sep + ')|)'
                        else:
                            # ** followed by something else, treat as two regular stars
                            i.rewind(1)
                            if self.is_bytes:
                                return b'[^' + self.norm_slash.encode('latin-1') + b']*[^' + self.norm_slash.encode('latin-1') + b']*'
                            else:
                                return '[^' + _re.escape(self.norm_slash) + ']*[^' + _re.escape(self.norm_slash) + ']*'
                    except StopIteration:
                        # ** at end of pattern - match everything
                        return '.*'
                else:
                    # Single * - should not match path separators in pathname mode
                    i.rewind(1)
                    if self.is_bytes:
                        return b'[^' + self.norm_slash.encode('latin-1') + b']*'
                    else:
                        return '[^' + _re.escape(self.norm_slash) + ']*'
            except StopIteration:
                # Single * at end - should not match path separators in pathname mode
                if self.is_bytes:
                    return b'[^' + self.norm_slash.encode('latin-1') + b']*'
                else:
                    return '[^' + _re.escape(self.norm_slash) + ']*'
        else:
            # Non-pathname mode - match anything
            return '.*'

    def parse(self):
        """Start parsing the pattern."""
        result = []
        exclude_result = []

        pattern = self.pattern.decode('latin-1') if self.is_bytes else self.pattern

        if self.extra and pattern[0:1] == '-':
            current = exclude_result
            pattern = pattern[1:]
            current.append('')
        else:
            current = result
            current.append('')

        first = True
        i = StringIter(pattern)
        iter(i)
        for c in i:
            if c == '*':
                current.append(self._handle_star(i, first))
            elif c == '?':
                current.append('.')
            elif self.extra and c == '|':
                try:
                    c = next(i)
                    if c == '-':
                        current = exclude_result
                    else:
                        current = result
                        i.rewind(1)
                except StopIteration:
                    # No need to append | as we are at the end.
                    current = result
                # Only append if we've already started the pattern
                if current:
                    current.append('|')
                first = True
                continue
            elif c == '/':
                if self.pathname:
                    # In pathname mode, normalize path separators
                    current.append(self.path_sep)
                else:
                    current.append(_re.escape(self.norm_slash))
            elif c == '\\\\':
                index = i.index
                try:
                    peek = next(i)
                    i.rewind(1)

                    # In pathname mode on Windows, check if this should be a path separator
                    if self.pathname and not _is_case_sensitive() and peek not in _WILDCARD_CHARS:
                        # This could be a path separator, but we need to check for escapes
                        if self.string_escapes and (peek in _STANDARD_ESCAPES or peek in _CHAR_ESCAPES or
                                                   peek in _UCHAR_ESCAPES or peek == 'N' or peek in _OCTAL):
                            # This is an escape sequence
                            current.append(self._references(i))
                        else:
                            # This is a path separator
                            next(i)  # Skip the next character
                            current.append(self.path_sep)
                    else:
                        # This is an escape sequence or not Windows pathname mode
                        current.append(self._references(i))
                except StopIteration:
                    if self.pathname and not _is_case_sensitive():
                        # Backslash at end in Windows pathname mode
                        current.append(self.path_sep)
                    else:
                        current.append(r'\\\\')
            elif c == '[':
                index = i.index
                try:
                    current.append(self._sequence(i))
                except StopIteration:
                    i.rewind(i.index - index)
                    # When we have an invalid bracket expression like [!],
                    # we need to escape it properly
                    current.append(r'\\[')
                    # Continue parsing the rest which will handle ! and ]
            else:
                current.append(_re.escape(c))
            first = False

        if not result:
            result.append('.*')
        case_flag = 'i' if not self.case_sensitive else ''
        if PY36:
            pattern = r'(?s%s:%s)\\Z' % (case_flag, ''.join(result))
            exclude_pattern = r'(?s%s:%s)\\Z' % (case_flag, ''.join(exclude_result))
        else:
            pattern = r'(?ms%s)(?:%s)\\Z' % (case_flag, ''.join(result))
            exclude_pattern = r'(?ms%s)(?:%s)\\Z' % (case_flag, ''.join(exclude_result))

        if self.is_bytes:
            if pattern is not None:
                pattern = pattern.encode('latin-1')
            if exclude_pattern is not None:
                exclude_pattern = exclude_pattern.encode('latin-1')

        return pattern, exclude_pattern


# ============================================================================
# Public API
# ============================================================================

def _norm_slash(name):
    """Normalize path slashes."""
    if isinstance(name, str):
        return name.replace('/', "\\\\") if not _is_case_sensitive() else name
    else:
        return name.replace(b'/', b"\\\\") if not _is_case_sensitive() else name


@_functools.lru_cache(maxsize=256, typed=True)
def _compile(pattern, flags):
    """Compile patterns."""
    p1, p2 = translate(pattern, flags)

    if p1 is not None:
        p1 = _re.compile(p1)
    if p2 is not None:
        p2 = _re.compile(p2)
    return WcMatch(p1, p2)


def translate(pattern, flags=0):
    """Translate fnmatch pattern."""
    return Parser(pattern, flags).parse()


def fnmatch(filename, pattern, flags=0):
    """Check if filename matches pattern."""
    return _compile(pattern, flags & FLAG_MASK).match(_norm_slash(filename))


def filter(filenames, pattern, flags=0):
    """Filter names using pattern."""
    matches = []
    obj = _compile(pattern, flags & FLAG_MASK)

    for filename in filenames:
        filename = _norm_slash(filename)
        if obj.match(filename):
            matches.append(filename)
    return matches
