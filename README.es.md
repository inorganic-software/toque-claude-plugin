# toque para Claude Code

[In English](README.md)

Un plugin de [Claude Code](https://code.claude.com/docs/en/overview) para [toque.cc](https://toque.cc), un servicio que
envía SMS a móviles españoles. Tú dices lo que quieres y Claude da los pasos contigo:

- **Una campaña de SMS.** Saca tu lista de un Excel, un CSV o una base de datos, escribe el mensaje contigo, te dice lo
  que cuesta, la envía cuando dices que sí y te cuenta cómo va.
- **SMS desde tu propio sistema.** Escribe el código que llama a la API de toque.cc, o un script o un job de CI, con sus
  tests.
- **Para empezar.** Una cuenta, una API key y el comando `toque`.

## Instálalo

En Claude Code, una línea y después la otra:

```text
/plugin marketplace add inorganic-software/toque-claude-plugin
/plugin install toque@inorganic
```

La primera línea añade este repositorio como marketplace, que es de donde Claude Code instala los plugins, con el nombre
`inorganic`. La segunda instala el plugin. Si Claude Code te enseña sus detalles, elige instalarlo para ti.

Puedes hacer lo mismo en una terminal, con `claude plugin marketplace add inorganic-software/toque-claude-plugin` y
`claude plugin install toque@inorganic`.

## Qué puedes decir

| Para | Di, por ejemplo | O escribe |
|---|---|---|
| Empezar con toque.cc | «Configura toque» | `/toque:setup` |
| Enviar una campaña | «Manda un SMS a los clientes de pedidos.xlsx: su pedido está listo» | `/toque:campaign` |
| Enviar SMS desde tu código | «Cuando un pedido esté listo, la tienda tiene que mandar un SMS al cliente» | `/toque:integrate` |

Empieza por la primera si todavía no tienes cuenta en toque.cc. Después también puedes preguntar «¿Cómo va la campaña?»
o decir «Párala».

## Qué necesitas

- **Claude Code** 2.1.211 o posterior. En una terminal, `claude --version` te dice cuál tienes. Con una anterior, la
  pregunta que sale antes de un envío puede faltar cuando Claude Code trabaja en modo automático.
- **Git**, con el que Claude Code descarga el plugin. En Windows, [Git for Windows](https://git-scm.com/downloads/win):
  las campañas, la pregunta que sale antes de un envío y el candado de tus listas necesitan también el shell que trae.
- **Una cuenta en toque.cc**, con créditos: cada parte de un SMS cuesta uno, por cada persona. Para escribir y probar el
  código de tu sistema todavía no te hace falta.
- **Para las campañas**, Python 3.9 o posterior, que lee tu lista, y el comando `toque`, 0.6.1 o posterior.
  `/toque:setup` instala `toque`, solo para tu usuario, después de preguntarte.

## Antes de que salga un SMS

1. Claude comprueba la campaña con toque.cc, sin enviar nada, y te dice cuántos mensajes hay, cuántos créditos cuestan y
   qué saldo tienes.
2. Te enseña un resumen y espera a que digas que sí.
3. Claude Code te pregunta otra vez: «Esto envía SMS reales y gasta créditos». La campaña solo sale si lo apruebas.

La tercera pregunta no depende de Claude. La hace un hook del plugin, que es un programa pequeño que Claude Code ejecuta
antes de cada comando, siempre que un comando va a enviar. La hace también aunque le hayas dicho a Claude que no
pregunte. Es a propósito: un SMS enviado no se puede recuperar. Cuando lo que envía puede estar solo en el texto de un
comando, como cuando Claude escribe el código de tu sistema, la pregunta empieza por «Esto puede enviar SMS reales y
gastar créditos». Si una campaña puede haber salido ya, es otra: «Esto envía la campaña otra vez».

**Lo que el hook no ve.** Esa pregunta no sale con:

- Un envío dentro de un script o de un programa tuyo, como tus tests o tu aplicación.
- Un envío con un programa que no tiene `toque` en su nombre, como una copia del comando con otro nombre.
- Cualquier envío en Windows sin Git for Windows: allí no hay un `sh` que la haga.

Cuando Claude trabaja en tu código, el plugin le dice que lo ejecute con una clave que no sirve y con una dirección de
tu propia máquina.

## Menos preguntas

Claude Code pregunta también antes de otros comandos. Lo que permite una skill del plugin termina con tu siguiente
mensaje, así que en una campaña, que es una conversación, pregunta casi en cada paso.

Puedes permitir estos cuatro para siempre, porque no envían ningún SMS. Los tres primeros comprueban una campaña, listan
tus campañas y dicen cómo va una. El último lee tu lista, y dice los nombres de sus columnas, cuántas filas tiene y
cuáles tienen un problema. Escríbelos en `~/.claude/settings.json` o, uno a uno, en `/permissions`:

```json
{
  "permissions": {
    "allow": [
      "Bash(toque sms check --no-preview *)",
      "Bash(toque sms list *)",
      "Bash(toque sms status *)",
      "Bash(python3 -I \"PATH/scripts/recipients.py\" *)"
    ]
  }
}
```

- Copia el primero entero. Sin `--no-preview`, una comprobación le enseña a Claude los primeros mensajes, con los datos
  de tus clientes.
- Si uno de los tres primeros lleva otra dirección, otra configuración u otra clave, o una opción que enseña los
  mensajes, el hook te pregunta igualmente: podría mandar tu API key y tu lista a otra persona.
- La primera fila de tu lista tiene que ser la de los nombres de las columnas. Esa fila es la que enseña el último y, si
  en ella hay un cliente, puede enseñar sus datos.
- En el último, `PATH` es la carpeta del plugin, como la ves cuando Claude Code pregunta por ese comando. Lleva la
  versión, así que cambia con cada actualización, y Claude Code vuelve a preguntar hasta que la corrijas.

**No permitas nunca `send-campaign.sh`**, que es lo que envía, ni una regla que lo incluya, como todo lo que empieza por
`sh`.

## Tus datos

| Qué | Adónde va |
|---|---|
| Lo que escribes, el texto del mensaje, los nombres de las columnas de tu lista, cuántas filas tiene | A Claude, como el resto de lo que haces en Claude Code |
| Tu lista de clientes | Se queda en tu proyecto, en `toque-campaigns/`, que git no guarda. Va a toque.cc con el mensaje, para comprobarlo y para enviarlo. Una de más de 200 KB se sube antes y, si ninguna campaña la usa, se borra a los dos días. El apartado siguiente dice qué impide que Claude la abra |
| El teléfono de un SMS de prueba, si quieres uno | A Claude y a toque.cc |
| Tu API key | Se queda en tu máquina, y `toque` o tu código se la dan a toque.cc. El plugin le dice a Claude que no la pida y que no la lea |

- Cuando una campaña termina, Claude te ofrece borrar las listas que ha hecho.
- El plugin no recoge nada: no manda a nadie datos de cómo lo usas.
- `toque` es otro programa, con
  [sus propias condiciones](https://storage.googleapis.com/prod-el-toque-public-assets/cli/latest/CLI-TERMS.txt). Cuando
  falla, manda a toque.cc un informe del error, con el comando y tu sistema, y sin los teléfonos, los mensajes ni las
  claves.

## Lo que Claude no abre

Claude no necesita ver los datos de tus clientes, y lo que abre se queda en la conversación. Otro hook del plugin mira
cada fichero que Claude va a leer, y cada comando, antes de que se ejecute:

| Fichero | Qué pasa |
|---|---|
| Las listas que ha hecho el plugin en `toque-campaigns/`, y cualquier otro `.csv`, `.tsv`, `.json` o `.xlsx` que haya ahí, menos los ejemplos y las pruebas que escribe Claude | Tienen un candado. Claude recibe un no, y qué puede usar en su lugar. Tú sí puedes abrirlos |
| Tu propio fichero, cuando ya ha salido de él una lista | Claude Code te pregunta: «Esto puede enseñarle a Claude los datos de tus clientes». Di que no, a no ser que quieras que los vea |
| Tu propio fichero antes de eso, los errores de una base de datos y lo que enseña `toque`: teléfonos con `toque sms messages`, y mensajes con una comprobación sin `--no-preview` | Es solo una instrucción: el plugin le dice a Claude que no los abra, y que no le pida eso a `toque` |

Es un candado contra un despiste de Claude, no contra alguien que quiera saltárselo. El hook mira los nombres que hay en
un comando y no los sigue: no ve un script que abre el fichero, una copia con otro nombre ni una búsqueda en una carpeta
entera, como `grep -r`. Y no funciona en Windows sin Git for Windows.

El plugin apunta la ruta de cada fichero tuyo en `toque-campaigns/.sources`. Si no quieres la pregunta para uno de
ellos, quita su línea. La siguiente lista que salga de él la vuelve a apuntar.

## Actualizaciones

Claude Code no actualiza por sí mismo los plugins de un marketplace como este, a no ser que lo actives: escribe
`/plugin`, ve a **Marketplaces**, elige `inorganic` y activa la actualización automática.

A mano, en una terminal: `claude plugin update toque@inorganic`. La versión nueva funciona cuando vuelves a abrir Claude
Code, o cuando escribes `/reload-plugins`. El [registro de cambios](plugins/toque/CHANGELOG.md), en inglés, dice qué hay
de nuevo.

Para quedarte en una versión, añade este repositorio con su etiqueta, que está en sus
[releases](https://github.com/inorganic-software/toque-claude-plugin/releases):
`/plugin marketplace add inorganic-software/toque-claude-plugin#toque--v0.2.0`. Si lo habías añadido sin etiqueta,
quítalo antes, como se dice abajo. Eso desinstala también el plugin, así que vuelve a instalarlo cuando hayas añadido la
etiqueta.

## Quítalo

```text
claude plugin uninstall toque@inorganic
claude plugin marketplace remove inorganic
```

Esto no toca lo que no es el plugin:

- tus listas, en el `toque-campaigns/` de cada proyecto;
- el comando `toque`, en `~/.local/bin`;
- tu API key, en `~/.config/toque/env` o, en Windows, en la `TOQUE_API_KEY` de tu usuario. Revócala en
  https://toque.cc/dashboard/apikeys si no la vas a usar.

## Límites

- toque.cc envía solo a móviles españoles. No programa una campaña para más tarde y no lee respuestas: quien no quiera
  más mensajes necesita otra forma de decírtelo.
- Para una oferta o una promoción, la ley española pide consentimiento, y una forma de decir que no en cada mensaje. El
  plugin te lo recuerda y no lo comprueba. No es asesoramiento legal.
- Claude se puede equivocar. Lee el resumen antes de decir que sí: el mensaje, cuántas personas y lo que cuesta.
- Lo que no ha probado nadie todavía: una campaña a teléfonos reales, una lista de más de 200 KB, Windows, macOS, y
  una lista de MariaDB, BigQuery o SQL Server.

## Ayuda

- Algo no funciona, o echas algo de menos:
  [abre una issue](https://github.com/inorganic-software/toque-claude-plugin/issues). No pongas en ella una API key ni
  datos de un cliente.
- Un problema de seguridad: [SECURITY.md](SECURITY.md).
- Quieres cambiar el plugin: [CONTRIBUTING.md](CONTRIBUTING.md).

El plugin tiene la [licencia MIT](LICENSE).
