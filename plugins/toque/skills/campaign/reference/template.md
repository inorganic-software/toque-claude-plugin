# How to write `message.txt`

One text for everybody, with the values of each person in their places. End the file without a line end: it counts as a
character.

## Variables

A column goes in the text as `{{.Name}}`. The name is the header, without its spaces, hyphens and underscores, and with
each word in lower case but for its first letter:

| Header | In the message |
|---|---|
| `nombre` | `{{.Nombre}}` |
| `fecha_entrega` | `{{.FechaEntrega}}` |
| `Fecha entrega` | `{{.FechaEntrega}}` |
| `fechaEntrega` | `{{.Fechaentrega}}` |
| `CÓDIGO` | `{{.Código}}` |
| `Importe (€)` | None. Give it another name: `--column "Importe (€)=importe"`, and it is `{{.Importe}}` |

`build` prints the name of each column: copy it from there. A name that the list does not have is an error of the check,
`missing_variable`.

Besides text and variables there are only `{{if}}`, `{{else}}`, `{{with}}`, `{{end}}` and comparisons such as
`{{if eq .Tienda "Norte"}}`. There are no loops.

## Values

- **Empty.** `build` says how many there are of each column. Write the sentence so that it is right without the value,
  with the space inside the condition: `Hola{{if .Nombre}} {{.Nombre}}{{end}}, tu pedido` gives "Hola Ana, tu pedido"
  and "Hola, tu pedido". Or give another text: `{{if .Tienda}}en {{.Tienda}}{{else}}en tu tienda{{end}}`.
- **Long.** `inspect` says the longest of each column: count the message with that one too.
- **As they come.** A date or an amount goes out as it is in the list. Units go in the text: `{{.Importe}} euros`.

## Length and cost

A message costs one credit for each part, and for each person.

| Its characters | One part | Each part, when there are more |
|---|---|---|
| All in the basic alphabet | 160 | 153 |
| One or more out of it | 70 | 67 |

The basic alphabet, GSM 03.38, has more than it seems and less than Spanish needs:

- One place: letters without an accent, figures, `ñ Ñ ü Ü é É à è ì ò ù Ç`,
  `¿ ? ¡ ! . , : ; ' " ( ) @ # % & / + - * = _ $`.
- Two places: `€ [ ] { } \ ^ ~ |`.
- Not in it: `á í ó ú Á Í Ó Ú À È Ò ç ï`, `º ª · « » “ ” ‘ ’ – — …`, and any emoji.

So "mañana", "café" and "¿vienes?" are in it, and "día" and "información" are not. When one of those makes a message
cost more, look for another word first ("el 12/01" for "el día 12"). To leave the accent out is a mistake in the text of
a company: offer it, with what it saves, and the person decides. A quote or a hyphen that a word processor has changed
for a longer one costs the same as an accent, and nobody sees it: write the plain ones.

A letter in a value, such as the "í" of "María", counts only in the messages that have it. `Encoding`, in the check,
says how many are out of the alphabet (UCS-2), and `Longest` the parts of the longest one.

Count the characters with a command, not by eye. This is the length of a message with its values:

```sh
python3 -I -c 'import sys; print(len(sys.argv[1]))' 'Hola Ana, tu pedido llega el 12/01/2027.'
```

`message.txt` has 5120 bytes at most, and a message with its values 1600 characters.

## What it says

- **Who speaks, first.** The number is the one of the service, and nobody knows it: the text has to say the company.
- **What it is about, with its data**: the day as a date ("el 12/01" and not "mañana", which may be read the day after),
  the time, the place.
- **What to do, if there is something to do.** Nobody reads the replies: give a phone or a link, and never "responde a
  este SMS" nor "envía BAJA".
- **Links** whole, with `https://`, in the company's own domain. A shortened one hides where it goes, as frauds do. No
  personal data in it.
- **It shows on a locked phone.** Nothing on health, debts or anything else that others should not read, and no
  passwords.
- **A promotion** also needs its conditions and a way to say no: [compliance.md](compliance.md).

## Examples

**A reminder.** Not `Recuerda tu cita de mañana a las 10:30`: whose, and which day?

```text
Taller Norte: hola {{.Nombre}}, te esperamos el {{.Fecha}} a las {{.Hora}}. Si no puedes venir, avisa en el 600000002.
```

With `Nombre=Ana`, `Fecha=12/01/2027`, `Hora=10:30`: 106 characters, 1 part.

**A delivery.** Not `Su envío está retenido. Actualice sus datos aquí:` and a short link: it is what a fraud says, and
with its accents it costs double.

```text
Tienda Norte: tu pedido {{.Pedido}} llega el {{.FechaEntrega}}. Para cambiarlo: https://example.com/envios
```

With `Pedido=A-1042`, `FechaEntrega=12/01/2027`: 94 characters, 1 part.

**A promotion.** Not `¡¡OFERTÓN!! Últimos días 🔥 Responde BAJA para no recibir más`: no company, no conditions, a way
out that nobody reads, and 70 characters for each part.

```text
Tienda Norte: rebajas de enero, 20% en abrigos hasta el 31/01. Condiciones: https://example.com/enero Baja: https://example.com/baja
```

With no values: 132 characters, 1 part.
