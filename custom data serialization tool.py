# cdfs.py
# Custom Delimited Format for Structures (CDFS)
# Serializer, Parser, and Schema Validator - pure Python (no external libs)

import re

# ---------- Tokenizer ----------
TOKEN_SPEC = [
    ("NUMBER",   r'-?\d+\.\d+|-?\d+'),  # floats and ints (we'll disambiguate later)
    ("STRING",   r'"(?:\\.|[^"\\])*"'), # double-quoted string with escapes
    ("IDENT",    r'[A-Za-z_][A-Za-z0-9_]*'),
    ("LPAR",     r'\('),
    ("RPAR",     r'\)'),
    ("LANG",     r'<'),
    ("RANG",     r'>'),
    ("COMMA",    r','),
    ("SEMI",     r';'),
    ("EQ",       r'='),
    ("TRUE",     r'\btrue\b'),
    ("FALSE",    r'\bfalse\b'),
    ("NULL",     r'\bnull\b'),
    ("HASH",     r'\#'),                 # comment start
    ("WS",       r'[ \t\n\r]+'),
    ("MISMATCH", r'.'),
]
TOKEN_RE = re.compile("|".join("(?P<%s>%s)" % pair for pair in TOKEN_SPEC))

class Token:
    def __init__(self, typ, val, pos):
        self.type = typ
        self.value = val
        self.pos = pos
    def __repr__(self):
        return f"Token({self.type}, {self.value!r}, {self.pos})"

def tokenize(text):
    pos = 0
    for mo in TOKEN_RE.finditer(text):
        kind = mo.lastgroup
        value = mo.group()
        start = mo.start()
        if kind == "WS":
            continue
        if kind == "HASH":
            # skip until end of line
            # find newline after start
            nl = text.find('\n', start)
            if nl == -1:
                break
            # advance iterator by moving position: we cannot move iterator, so slice input
            # workaround: yield a special COMMENT token and parser will skip
            yield Token("COMMENT", text[start:nl], start)
            continue
        if kind == "MISMATCH":
            raise SyntaxError(f"Unexpected character {value!r} at {start}")
        yield Token(kind, value, start)

# ---------- Parser ----------
class Parser:
    def __init__(self, tokens):
        self.tokens = [t for t in tokens if t.type != "COMMENT"]
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def next(self):
        t = self.peek()
        if t:
            self.i += 1
        return t

    def expect(self, *types):
        t = self.peek()
        if not t or t.type not in types:
            raise SyntaxError(f"Expected one of {types} at pos {t.pos if t else 'EOF'} but got {t}")
        return self.next()

    def parse(self):
        t = self.peek()
        if not t:
            return None
        val = self.parse_value()
        if self.peek() is not None:
            raise SyntaxError(f"Extra token after document at pos {self.peek().pos}")
        return val

    def parse_value(self):
        t = self.peek()
        if not t:
            raise SyntaxError("Unexpected EOF while parsing value")
        if t.type == "STRING":
            self.next()
            return self._unescape_string(t.value)
        if t.type in ("NUMBER",):
            self.next()
            if '.' in t.value:
                return float(t.value)
            else:
                return int(t.value)
        if t.type == "TRUE":
            self.next(); return True
        if t.type == "FALSE":
            self.next(); return False
        if t.type == "NULL":
            self.next(); return None
        if t.type == "LPAR":
            return self.parse_list()
        if t.type == "LANG":
            return self.parse_object()
        raise SyntaxError(f"Unexpected token {t} while parsing value")

    def parse_list(self):
        self.expect("LPAR")
        items = []
        # empty list
        if self.peek() and self.peek().type == "RPAR":
            self.next()
            return items
        while True:
            items.append(self.parse_value())
            t = self.peek()
            if not t:
                raise SyntaxError("Unterminated list (missing ')')")
            if t.type == "COMMA":
                self.next()
                continue
            if t.type == "RPAR":
                self.next()
                break
            raise SyntaxError(f"Unexpected token in list: {t}")
        return items

    def parse_object(self):
        self.expect("LANG")
        obj = {}
        # allow empty object
        if self.peek() and self.peek().type == "RANG":
            self.next()
            return obj
        while True:
            key_tok = self.expect("IDENT")
            key = key_tok.value
            self.expect("EQ")
            value = self.parse_value()
            if key in obj:
                raise SyntaxError(f"Duplicate key {key} at pos {key_tok.pos}")
            obj[key] = value
            t = self.peek()
            if not t:
                raise SyntaxError("Unterminated object (missing '>')")
            if t.type == "SEMI":
                self.next()
                # allow trailing semicolon before >
                if self.peek() and self.peek().type == "RANG":
                    self.next()
                    break
                continue
            if t.type == "RANG":
                self.next()
                break
            raise SyntaxError(f"Unexpected token in object: {t}")
        return obj

    def _unescape_string(self, raw):
        # raw includes surrounding quotes
        inner = raw[1:-1]
        return inner.replace(r'\"', '"').replace(r'\\', '\\')

def loads(text):
    tokens = tokenize(text)
    p = Parser(tokens)
    return p.parse()

# ---------- Serializer ----------
def _escape_string(s: str) -> str:
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'

def dumps(obj) -> str:
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, (int,)) and not isinstance(obj, bool):
        return str(obj)
    if isinstance(obj, float):
        return str(obj)
    if isinstance(obj, str):
        return _escape_string(obj)
    if isinstance(obj, list) or isinstance(obj, tuple):
        return "(" + ",".join(dumps(x) for x in obj) + ")"
    if isinstance(obj, dict):
        pairs = []
        for k, v in obj.items():
            if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', k):
                raise ValueError(f"Invalid key name for serialization: {k!r}")
            pairs.append(f"{k}={dumps(v)}")
        return "<" + "; ".join(pairs) + ">"
    raise TypeError(f"Cannot serialize type {type(obj)}")

# ---------- Schema Validator ----------
# Schema expressed as nested dicts/lists with type descriptors:
# Primitive types: "string", "int", "float", "bool", "null", "number" (int|float), "any"
# Object: {"type":"object", "fields": {"name":"string", "age":"int"}, "required": ["name"]}
# List: {"type":"list", "items": <schema>}
# Example:
# schema = {"type":"object", "fields": {"name":"string", "scores": {"type":"list", "items":"number"}}, "required":["name"]}

class ValidationError(Exception):
    pass

def validate(schema, data, path="root"):
    if schema == "any":
        return True
    if isinstance(schema, str):
        _validate_primitive(schema, data, path)
        return True
    if isinstance(schema, dict):
        t = schema.get("type")
        if t == "object":
            if not isinstance(data, dict):
                raise ValidationError(f"{path}: expected object")
            fields = schema.get("fields", {})
            required = set(schema.get("required", []))
            # check required
            for r in required:
                if r not in data:
                    raise ValidationError(f"{path}: missing required field {r}")
            # validate present fields
            for key, val in data.items():
                if key in fields:
                    validate(fields[key], val, path + "." + key)
                else:
                    if not schema.get("allow_extra", False):
                        raise ValidationError(f"{path}: unexpected field {key}")
            return True
        if t == "list":
            if not isinstance(data, list):
                raise ValidationError(f"{path}: expected list")
            item_schema = schema.get("items", "any")
            for idx, it in enumerate(data):
                validate(item_schema, it, f"{path}[{idx}]")
            return True
        # alternative: inline union e.g. {"oneOf": ["string","null"]}
        if "oneOf" in schema:
            last_err = None
            for s in schema["oneOf"]:
                try:
                    validate(s, data, path)
                    return True
                except ValidationError as e:
                    last_err = e
            raise ValidationError(f"{path}: does not match any of allowed types ({last_err})")
        raise ValidationError(f"{path}: unknown schema descriptor {schema}")
    raise ValidationError(f"{path}: invalid schema format")

def _validate_primitive(schema_type, data, path):
    if schema_type == "string":
        if not isinstance(data, str):
            raise ValidationError(f"{path}: expected string")
    elif schema_type == "int":
        if not isinstance(data, int) or isinstance(data, bool):
            raise ValidationError(f"{path}: expected int")
    elif schema_type == "float":
        if not isinstance(data, float):
            raise ValidationError(f"{path}: expected float")
    elif schema_type == "number":
        if not (isinstance(data, (int, float)) and not isinstance(data, bool)):
            raise ValidationError(f"{path}: expected number")
    elif schema_type == "bool":
        if not isinstance(data, bool):
            raise ValidationError(f"{path}: expected bool")
    elif schema_type == "null":
        if data is not None:
            raise ValidationError(f"{path}: expected null")
    elif schema_type == "any":
        return
    else:
        raise ValidationError(f"{path}: unknown primitive {schema_type}")

# ---------- Examples / basic tests ----------
if __name__ == "__main__":
    sample = {
        "name": "Alice",
        "age": 30,
        "active": True,
        "tags": ["friend", "colleague"],
        "address": {
            "city": "Metropolis",
            "zip": 12345
        },
        "scores": [95.5, 88, 76]
    }

    s = dumps(sample)
    print("Serialized:")
    print(s)
    print()

    parsed = loads(s)
    print("Parsed back:")
    print(parsed)
    print()

    # validator
    schema = {
        "type": "object",
        "fields": {
            "name": "string",
            "age": "int",
            "active": "bool",
            "tags": {"type":"list", "items":"string"},
            "address": {"type":"object", "fields":{"city":"string","zip":"int"}, "required":["city","zip"]},
            "scores": {"type":"list","items":"number"}
        },
        "required": ["name", "age"]
    }

    try:
        validate(schema, parsed)
        print("Validation: OK")
    except ValidationError as e:
        print("Validation failed:", e)

    # parsing error tests
    try:
        bad = '<name="Missing end"'
        loads(bad)
    except Exception as e:
        print("Caught parse error:", e)