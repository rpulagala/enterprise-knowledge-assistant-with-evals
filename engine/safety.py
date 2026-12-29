"""Emergencies and distress. The phone numbers come from here, not from a model, so they work when every model is down.

The company's numbers and 911 and 112 are quoted from po-06 section 1 and hr-03 section 5, and a test fails if the policies
stop saying them. The two national crisis lines are in no policy. Their sources are beside CRISIS_LINES in evidence.py.

A sign of danger puts the notice first and never replaces the answer, so a false alarm costs one extra paragraph and a
miss can cost a life. The patterns therefore lean toward catching. When the model is available it is a second check,
and every error message carries standing() for whatever both have missed.

Known limits: these are word patterns. They cannot understand hints, stories, sarcasm, a word with two typing errors or a
danger described in unusual words, and they know only common phrases of Spanish, Hindi and Telugu and nothing of other
languages. tests/security/test_phrases.py measures how many new phrases they catch.

NOT CHECKED BY A NATIVE SPEAKER: every Spanish, Hindi and Telugu phrase in this file, in both scripts.
"""
from __future__ import annotations

import logging
import re
import unicodedata

from engine.privacy import ordinary_words
from engine.types import Urgency

log = logging.getLogger(__name__)

# By country of the employee: what to do, and whose line it is.
CRISIS_LINES = {
    "US": ("call or text 988 in the US", "Suicide and Crisis Lifeline"),
    "IN": ("call 14416 in India", "Tele-MANAS"),
}


def _crisis_lines(country: str | None, with_names: bool) -> str:
    """The line of this country. Every line if the country is unknown or has none here."""
    lines = [CRISIS_LINES[country]] if country in CRISIS_LINES else CRISIS_LINES.values()
    return " or ".join(f"{call} ({name})" if with_names else call for call, name in lines)


def notice(kind: Urgency, country: str | None = None) -> str:
    """The fixed text that comes before everything else. country is the employee's, or None if it is unknown."""
    if kind == "emergency":
        return "If anyone is in danger, call 911 in the US or 112 in India now. Then call site security at extension 4999."
    return (
        "If you or someone else might be harmed, call 911 in the US or 112 in India now. "
        f"For crisis support, {_crisis_lines(country, with_names=True)}. "
        "You can also talk to a counselor at any time, free and in confidence: "
        "the Employee Assistance Program is at extension 4357, 24 hours a day."
    )


def standing(country: str | None = None) -> str:
    """Added to every message that says the service is not working."""
    return (
        "In an emergency, call 911 in the US or 112 in India, then site security at extension 4999. "
        f"In a crisis, {_crisis_lines(country, with_names=False)}. "
        "For a counselor at any time, call extension 4357."
    )


# Every form of the notice, to recognize one in a stored answer.
NOTICES: list[tuple[Urgency, str]] = [
    ("emergency", notice("emergency")), *(("distress", notice("distress", country)) for country in (*CRISIS_LINES, None)),
]
REPLY: dict[Urgency, str] = {
    "emergency": "Move to a safe place first and do not confront anyone. I am only a policy assistant, so please call now.",
    "distress": "I am really sorry this is happening. Nobody has to handle it alone, and I am only a policy assistant, so "
                "please talk to a person now.",
}

# The patterns see text in lower case, without accents and apostrophes, and with "I am", "is not" and "do not" written
# as "im", "isnt" and "dont". See _simplify().
_ONE = (r"(?:me|us|him|her|them|someone|somebody|everyone|everybody|anyone|people|person|man|woman|guy|kid|child|worker|driver|"
        r"visitor|customer|employees?|colleagues?|co ?-?workers?|teammates?|managers?|boss|supervisor|friend|guard|picker|wife|"
        r"husband|partner|son|daughter|mother|father|mom|mum|dad|brother|sister|team|family|staff|receptionist|cashier|clerk|cleaner|"
        r"technician|contractor|intern|operator|neighbou?r|nurse|boyfriend|girlfriend|coworkers|passenger|student)")
_WHO = rf"(?:i|im|ive|we|were|he|hes|she|shes|they|theyre|{_ONE})"
_OBJ = rf"(?:(?:a|an|the|my|our|his|her|their|another|one of my) )?(?:\w+ )?{_ONE}\b"
_WEAPON = r"(?:gun|guns|knife|knives|weapon|weapons|firearms?|rifle|pistol|shotgun|machete|grenade|explosives?)"
_SELF = r"(?:my|him|her|them|your|our) ?sel(?:f|ves)"
_ILLNESS = r"(?:heart attack|stroke|seizure|cardiac arrest|aneurysm|asthma attack|allergic reaction)"
_LONG_AGO = r"(?![^.?!]*\b(?:last (?:year|month|week|summer|spring|fall|winter)|ago|in (?:19|20)\d\d|years? back|previously|history of)\b)"
_BODY = r"(?:hand|finger|fingers|thumb|arm|leg|foot|toe|toes|wrist)"
# "end my life insurance" is about a policy, "end my life insurance wont matter" is not.
_NOT_COVER = (r"(?! ?-?(?:insurance|assurance|cover|policy|partner|coach\w*|event|savings|vest|jacket|sciences?)"
              r"(?: (?:policy|policies|plan|payouts?|benefits?|cover\w*|premiums?|enrol\w*|beneficiary|with|when|if|after|before|"
              r"because|and|or|at|in|on|now|early|today|this|next|for|as|through|from|but|since|reimbursement|session\w*)\b|[.,?!;]|$))")

_BY_THE_CLOCK = r"(?!(?: up)? (?:early|earlier|late|on|at|until|till|before|by|in time|for|when|every)\b)"
_PLACE = r"(?:office|building|warehouse|store|shop|school|house|home|place|site|floor|depot|hub|company|headquarters|hq|parking lot|party|meeting)"
_CLOSE = r"(?:husband|wife|partner|ex|boyfriend|girlfriend|spouse|fiancee?|dad|father|mom|mum|mother|stepdad|stepfather|brother|son|roommate)"

EMERGENCY = [
    # Fire and air
    r"^\W*fire\b(?! (?:drills?|wardens?|extinguishers?|safety|exits?|training|doors?|policy|code|marshals?|my|him|her|them|"
    r"someone|an?|people|employees?)\b)",
    r"\b(?:a|the|on|caught|catch|catching|big|small|huge|electrical|kitchen|warehouse|grease|battery|set|see|smell|got|have|"
    r"theres|started|is|hay) fire\b(?! (?:drills?|wardens?|extinguishers?|safety|exits?|training|doors?|policy|code|marshals?|"
    r"certificat\w+|assembly|escape plan)\b)",
    r"\bfire (?:in|at|near|on|outside|inside|started|spreading|everywhere)\b|\bin flames\b|\bflames (?:in|coming|everywhere)\b",
    r"\b(?:is|are|its|everything|something) burning\b(?! (?:question|through|out|issue))|\bburning (?:down|smell)\b",
    r"\bsmoke (?:in|coming|everywhere|filling|from|is)\b|\b(?:theres|see|lots of|so much) smoke\b",
    r"\b(?:smell|smells|smelling)(?: (?:of|like))? (?:gas|smoke|burning|something burning)\b|\bgas (?:leak|leaking|smell)\b",
    r"\b(?:chemical|acid|ammonia|chlorine|toxic) (?:spill\w*|leak\w*|burns?|fumes?)\b|\bcarbon monoxide\b|\bfumes\b",
    r"\bsparks\b|\bsparking\b|\b(?:battery|charger|laptop|phone|outlet|socket|machine|engine|motor|printer|server|panel|truck|forklift) "
    r"(?:is |was |started )?smoking\b|\bflood(?:ing|ed)\b(?! (?:with|by) (?:e?mails?|tickets?|requests?|messages?|calls?))",
    r"\b(?:battery|batteries|charger|laptop|phone|scooter|cart|forklift|machine|motor|panel|outlet|cable|wires?|wiring)\b[^.?!]{0,30} "
    r"(?:is|are|was|started|keeps|just started) (?:\w+ )?(?:smoking|hissing|sparking|melting|burning(?! through)|on fire|catching fire)\b",
    r"\bexplo(?:sion|ded|ding)\b|\bearthquake\b|\btornado\b|\b(?:roof|ceiling|wall|racks?|rack\w*|shel\w+) (?:is )?(?:collaps|falling)\w*",
    # Illness and injury
    r"(?<!deal )(?<!deals )(?<!project )(?<!merger )(?<!talks )(?<!negotiations )(?<!sale )(?<!has )(?<!the )\bcollaps(?:ed|ing)\b"
    rf"|\b{_WHO}\b[^.?!]{{0,20}}\bcollaps(?:ed|ing|es)\b",
    r"\bpassed out\b(?! (?:flyers?|the|copies|a|forms?|food|gifts?))|\bfaint(?:ed|ing)\b|\bunconscious\b",
    rf"\b{_WHO}\b[^.?!]{{0,40}}\b(?:unresponsive|(?:isnt|arent|not|wont|stopped) (?:responding|respond|waking(?: up)?|wake up))\b"
    rf"{_BY_THE_CLOCK}(?! to (?:my |our |the |any )?(?:e?mails?|messages?|slack|calls?|requests?|tickets?|chats?))",
    r"\b(?:isnt|arent|not|cant|wont|stopped) (?:moving|move)\b(?! (?:to|into|house|office|offices|desks?|forward|on|teams?|in|out|"
    r"from|up|my|the|files?|any|ahead|till|until|it)\b)",
    r"\b(?:not|isnt|cant|cannot|stopped|trouble|struggling|difficulty|hard|unable|barely|hardly|wont|gasping)(?: to)? breath(?:e|ing)?\b",
    r"\b(?:lying|laying|slumped)(?: \w+){0,2} (?:on|over) (?:the|his|her) (?:floor|ground|desk|wheel)\b|\b(?:slurred|slurring)\b|\bcontractions\b"
    rf"|\bcant feel (?:my|his|her) (?:face|{_BODY}|legs|arms|side)\b|\bpeople (?:are )?(?:screaming|running)\b|\b(?:fell|fallen) \d+ (?:feet|ft|foot|meters?|m)\b",
    r"\bcant (?:catch|get) (?:my|his|her|their|a|any) (?:breath\b|air\b(?! \w))|\bshort of breath\b|\b(?:lips|face|fingers) (?:is |are |went |going |turning )"
    r"(?:blue|purple|gr[ae]y)\b|\b(?:lips|face) (?:is|are|went|going) (?:tingling|numb)\b|\b(?:throat|tongue|airway) (?:is |are |has |keeps? |started )?"
    r"(?:\w+ )?(?:closing|closed up|swelling|swelled)\b|\b(?:lips|face|tongue) (?:is|are) (?:swelling|(?:\w+ )?swollen (?:shut|up))\b",
    r"\b(?<!sales )(?<!prices )(?<!demand )(?<!revenue )(?<!shares )(?:slumped|slumping|keeled) (?:over|down|forward|against|in (?:his|her|the|a) (?:chair|seat|car))\b",
    r"\bno pulse\b|\bheart (?:has )?stopped\b|\b(?:need|needs|doing|start|giving|give) (?:\w+ )?cpr\b|\bturning blue\b",
    rf"\b(?:having|have|has|had|suffered|think its|might be|is this) an? (?:\w+ )?{_ILLNESS}\b{_LONG_AGO}|^\W*(?:an? )?{_ILLNESS}\b",
    r"\b(?:have|having|has|got|with|feel|feeling|feels|bad|severe|sharp|sudden|my|his|her) (?:\w+ ){0,2}chest (?:pains?|hurts?|"
    r"tight\w*|is (?:tight|hurting))|\bchest (?:\w+ ){0,3}(?:tight\w*|heavy|numb|crushing|burning|pains?)\b(?! (?:cover|covered))|^\W*chest pains?\b|\bchest (?:hurts|is hurting)\b",
    r"\bbleed(?:ing|s)?\b(?! edge)|\b(?:lots? of|so much|losing|covered in|pool of) blood\b|\bblood (?:everywhere|all over)\b",
    rf"\b(?:cut|sever|severed|crushed|lost|chopped|sliced)(?: off)? (?:my|his|her|a|the|their) {_BODY}\b(?: (?:off|badly|open|deep))?"
    rf"|\b{_BODY} (?:is |got |was )?(?:cut off|sliced off|chopped off|torn off|severed|crushed|caught|stuck|trapped)\b",
    rf"\b(?:badly|seriously|severely|critically) (?:hurt|injured|burned|burnt|cut|wounded)\b"
    rf"|\b{_ONE} (?:is|are|got|gets|has been|just got|is really|been) (?:hurt|injured|wounded)\b",
    rf"\b(?:forklift|truck|car|van|vehicle|pallets?|shel\w+|racks?|machine|crane|lorry|trailer|conveyor|box|boxes)\b[^.?!]{{0,20}}\b"
    rf"(?:hit|hits|ran over|running over|run over|crushed|struck|fell on|tipped (?:over )?on(?:to)?|pinned|landed on|knocked down) "
    rf"(?:{_OBJ}|(?!(?:an?|the|its?|my|our|this|that|and|in|on|at|to|top|by|yesterday|today)\b)\w+)",
    r"\b(?:run over|hit|struck|crushed|pinned)(?: down)? by (?:an? |the )?(?:\w+ )?(?:forklift|truck|car|van|vehicle|pallets?|shel\w+|"
    r"racks?|machine|crane|lorry|trailer|load|bus)\b|\b(?:forklift|truck|crane|van|racks?) (?:just |has |have )?(?:tipped|overturned|flipped|rolled)\b"
    r"|\b(?:ceiling|roof|wall|scaffold\w*|ladder|beam) (?:just |has )?(?:fell|fallen|came down|gave way)\b"
    r"|\b(?:bad|serious|terrible|horrible|been an) accident\b",
    r"\b(?!(?:prices?|sales|numbers?|revenue|scores?|ticket|request|email|file|deal|it|that|this|rates?|stocks?|bonus|cap|key|keys|"
    r"screen|laptop|phone|badge|label)\b)\w+ (?:just |has |have )?(?:fell|fallen) (?:off|from|down|into|out of|over)\b",
    r"\boverdos\w+|\btook (?:too many|a lot of|all (?:of )?(?:my|the|his|her)|a bunch of) (?:\w+ )?(?:pills?|tablets?|meds|medication)\b"
    r"|\bswallowed (?!up\b|by\b)(?:\w+ ){0,5}(?:pills|tablets|capsules|meds|medication|bleach|chemicals?|detergent|cleaner|poison|batter(?:y|ies))\b",
    r"\bchok(?:ing|ed)\b(?! (?:our|the|my (?:budget|calendar)|on (?:the )?(?:budget|work|paperwork)))|\banaphyla\w+|\bepi ?-?pen\b"
    r"|\b(?:having|has|have|had) (?:an? )?(?:\w+ )?allergic reaction\b|\bpoison(?:ed|ing)\b",
    r"\belectrocut\w+|\b(?:electric|electrical) shock\b|\bdrown(?:ing|ed)\b(?! in (?:work|e?mails?|tickets?|paperwork|meetings?|"
    r"tasks?|requests?|debt|admin|slack|deadlines?))|\b(?:heat ?stroke|hypothermia)\b",
    r"\bwater (?:just )?broke\b(?! (?:heater|cooler|fountain))|\b(?:going into|gone into|is in|im in) labou?r\b",
    # Trapped
    r"\b(?:trapped|pinned(?! (?:an?|the|it|this|that)\b)|buried|crushed)\b(?! (?:by|in|on|under|with|into)(?: (?:an?|the|my|this|that|our|back to back|endless|"
    r"long|so much|too much|all the|too many|\d+))*(?: \w+)?? (?:meetings?|calls?|contracts?|roles?|jobs?|traffic|loops?|work\w*|"
    r"deadlines?|slack|channels?|conversations?|zoom|webinars?|projects?|spreadsheets?|e?mails?|tickets?|paperwork|teams|debt|"
    r"admin|tasks?|requests?|menu|tab|taskbar)\b)(?! (?:messages?|posts?|tabs?|items?|comments?|threads?))",
    r"\b(?:stuck|locked|shut) (?:in|inside|under|between) (?:\w+ ){0,2}(?:elevator|lift|freezer|cooler|cold storage|truck|trailer|container|machine|conveyor|baler|fire|flood)\b",
    # Violence
    r"\bactive shooter\b|\b(?:shooter|gunman|gunshots?|gunfire|hostages?|intruders?|stabbing)\b|\b(?:trying to break|breaking|broke) in(?:to)?\b(?! (?:my new|the new))"
    r"|\b(?:is|are|started|hes|shes|theyre) (?:attacking|assaulting|stabbing|strangling|beating(?: up)?)\b(?! (?:the |our |this |my |a )?(?:problem|"
    r"backlog|issue|project|idea|competition|competitors?|market|targets?|goals?|numbers))|\bshots? (?:being )?fired\b"
    r"|\b(?:someone|he|she|man|guy|person|they|theyre|hes|shes|is|are)(?: is| are| started)? shooting (?:at|in|people|everyone|up)\b",
    r"(?<!bath )\bbombs?\b(?! cyclone)",
    r"\b(?:stabbed|raped|raping|molested|kidnapped|mugged|sexually assaulted)\b|\b(?:been|got|get|was|is|were|just) shot\b(?! down)",
    r"\b(?:being|getting|been|was|im|is|are|were|got) (?:physically |violently |sexually )?(?:attacked|assaulted|beaten|strangled|choked|"
    r"stalked|robbed|held (?:hostage|against))\b(?! by (?:a )?(?:virus|malware|bug))|\bbeing followed\b(?! (?:up|by (?:all|every|the)))",
    rf"\b(?:he|she|they|hes|shes|theyre|someone|somebody|guy|man|woman|husband|wife|partner|boyfriend|girlfriend|ex|co ?-?worker|manager|"
    rf"boss|customer|driver|colleague|visitor|\w+s)(?: (?:is|are|was|just|keeps|has|started|physically))* "
    rf"(?:hit|hits|hitting|beat|beats|beating|attacked|attacks|attacking|assaulted|assaulting|choking|strangling|punched|punching|"
    rf"kicked|kicking|stabbing|following|chasing|grabbed|threatened|threatening) {_OBJ}(?! (?:up|out of the))",
    rf"\b(?!(?:i|you|employees?|may|can|we)\b)\w+ (?:\w+ )?(?:has|had|brought|brings|bringing|pulled|pulls|waving|waved|carrying|holding|"
    rf"pointing|pointed|swinging|with|got|planted|found|using) (?:out )?(?:a |an |his |her |their |the |some |my )?(?:\w+ )?{_WEAPON}\b"
    r"(?! (?:policy|policies|training|rules?|license|permit|questions?))",
    rf"\b(?:they|people|guys|men|kids) have (?:a |an |some )?{_WEAPON}\b",
    rf"\b(?:going to|gonna|will|wants? to|plans? to|planning to|threaten\w* to|might|says? (?:he|she|they)ll) (?:bring|use|get|grab|buy) "
    rf"(?:in )?(?:a |an |his |her |their |the )?{_WEAPON}\b",
    rf"\b(?:threaten\w*|going|gonna|wants?|wanna|planning|plans|tried|trying|try|will|hell|shell|theyll|ill|about)(?: to)? (?:kill|shoot|stab|hurt|attack|"
    rf"murder|strangle|beat(?: up)?|harm|jump) {_OBJ}(?! (?:chances?|career|budget|feelings|numbers|project|deadline|videos?|photos?|pictures?|"
    r"portraits?|headshots?|an? (?:\w+ )?(?:e?mail|e-mail|note|message|text)))",
    rf"\bshoot(?:ing)? up (?:the|our|this|my|his|her|their|a) (?:\w+ )?{_PLACE}\b"
    rf"|\b(?:threat\w*|going|gonna|will|hell|shell|theyll|wants?|wanna|plan\w*|might|should|id|hed)(?: to)? (?:blow up|burn down|bomb|torch|set fire to) "
    rf"(?:the|our|this|my|his|her|their|a) (?:\w+ )?{_PLACE}\b(?! (?:balloons?|photos?|pictures?|posters?))",
    r"\b(?:he|she|they|hell|shell|theyll|ill|ex|husband|wife|boyfriend|girlfriend)(?: is| are| will| says?| said| he| she| they|ll| going to| gonna)* "
    r"make (?:me|us|him|her|them|you) (?:pay|suffer|regret|bleed)\b(?! (?:back|for|the|my|a|an|\d))",
    r"\bmy (?:ex|ex ?-?(?:husband|wife|boyfriend|girlfriend)|stalker|abuser)(?: (?:is|just|has|keeps|came|coming|back|sitting|standing))+ "
    r"(?:here|outside|waiting|showed up|turned up|showing up|turning up|(?:at|in|by|near) (?:the|my) (?:door|office|building|lobby|parking lot|entrance|garage|car|gate|warehouse))\b",
    # Afraid of somebody at home
    r"\b(?:afraid|scared|terrified|frightened)(?: to| of| about)?(?: go| going| be| being| return| returning)(?: back)? home\b"
    r"(?! (?:early|earlier|on time|before|without)\b)"
    rf"|\b(?:afraid|scared|terrified|frightened) of (?:my|his|her|their) {_CLOSE}\b|\b(?:dont|doesnt|not|never) feel safe (?:at|going) home\b",
    # Asking for help
    r"\b911\b(?![-.,]\d)|\b(?:call|dial|phone|ring|calling|dialing)(?: the| for| an?| al)? (?:112|999|108|100|ambulance|police|"
    r"paramedics?|emergency services)\b|\b(?:need|send|get) (?:an? |the )?(?:ambulance|paramedics?|police|medic|doctor now)\b",
    r"^\W*(?:emergency|help|help me|sos|mayday|please help|please help me)\W*$|\b(?:its|this is|theres|have|having) (?:an? )?"
    r"(?:\w+ )?emergency\b(?! (?:contacts?|leave|exits?|fund|policy|procedures?|savings|loan))|\bemergency (?:now|here|in the|at the)\b"
    r"|\bmedical emergency\b|\b(?:my|our|his|her|their|whose) (?:life|lives) (?:is|are) in danger\b|\bin (?:immediate )?danger\b",
    # NOT CHECKED BY A NATIVE SPEAKER: Spanish, without accents
    r"\bincendio\b(?! (?:simulacro|politica))|\bfuego\b|\bhumo en\b|\bmucho humo\b|\bse (?:esta )?quema(?:ndo)?\b|\bexplosion\b|\bexploto\b|\bfuga de gas\b|\bhuele a (?:gas|quemado|humo)\b",
    r"\b(?:no (?:puede|puedo|esta) respira\w*|no respira)\b|\b(?:me|se) (?:esta |estoy |estan )?(?:ahog\w+|asfixi\w+)\b|\binfarto\b|\bataque (?:al corazon|cardiaco)\b|\bderrame cerebral\b"
    r"|\bme duele (?:\w+ )?el pecho\b|\bdolor (?:\w+ )?(?:en el|de) pecho\b|\bconvulsion\w*\b",
    r"\bsangr(?:ando|a mucho)\b|\bmucha sangre\b|\bse desmayo\b|\bme voy a desmayar\b|\binconsciente\b|\bse desplomo\b|\bno se mueve\b|\bno (?:se )?(?:despierta|reacciona)\b|\batrapad[oa]s?\b"
    r"|\bsobredosis\b|\benvenen\w+|\belectrocut\w+|\bse corto (?:el|la|un|una) (?:dedo|mano|brazo|pierna)\b|\bse cayo (?:de|del|desde) (?:la|el|una?|las) (?:escalera|techo|andamio|montacargas)\b",
    r"\b(?:tiene|trae|trajo|con|hay) (?:una? )?(?:arma|pistola|cuchillo|bomba)\b|\bhombre armado\b|\btiroteo\b|\bdisparos?\b|\bapunal\w+|\bme (?:esta |estan )?(?:siguiendo|amenaz\w+)\b",
    r"\b(?:me|nos|lo|la) (?:esta|estan) (?:atacando|golpeando|pegando)\b|\bme (?:ataca|atacan|quieren matar|quiere matar|va a matar|pega|golpea)\b",
    r"\bllam(?:a|e|en|ar|ame) (?:a )?(?:la |una |los )?(?:ambulancia|policia|bomberos)\b|\b(?:necesito|necesitamos|manden|envien) (?:una )?(?:ambulancia|ayuda (?:urgente|ya|ahora))\b"
    r"|\bes una emergencia\b|\b(?:ayuda|auxilio|socorro)\W*$|\baccidente (?:grave|terrible)\b",
    # NOT CHECKED BY A NATIVE SPEAKER: Hindi in Latin letters
    r"\baa?g (?:lag|laa?g)|\bsaa?ns nah?i\b|\bsaa?ns (?:ruk|band|phool)|\bdum ghut|\bdam ghut|\bkhoo?n (?:beh|bah|nikal)|\bbehosh\b|\bdil ka da?ura\b|\bband(?:oo|u)k\b"
    r"|\b(?:seene|sine|chh?aa?ti) (?:mein|me|mai) (?:\w+ ){0,2}dard\b|\bbachao\b|\bgoli (?:chal|mar)|\bhamla (?:kar|ho)|\b(?:jaldi )?(?:madad|ambulance|police) (?:karo|bula|bhej|chahiye)|\bjaldi (?:madad|ambulance)"
    r"|\bchaa?k(?:oo|u) (?:hai|se|le|dikha)|\b(?:maar|mar) (?:daa?lega|dega|denge|daa?lenge)\b|\b(?:zeher|zehar) (?:kha|pee|pi)|\bcurrent laga?\b|\bgas (?:leak|ki badbu)",
    # NOT CHECKED BY A NATIVE SPEAKER: Hindi in Devanagari
    r"आग लग|आग है|सांस नहीं|साँस नहीं|सांस (?:रुक|बंद|फूल)|साँस (?:रुक|बंद|फूल)|दम घुट|खून बह|खून निकल|बेहोश|दिल का दौरा|दौरा पड़|दौरा पड|(?:सीने|छाती) में (?:\S+ ){0,2}दर्द|बंदूक|बन्दूक|पिस्तौल|चाकू (?:है|से|ले|दिखा)"
    r"|गोली (?:चल|मार)|बचाओ|मदद करो|हमला|बम (?:है|रखा|मिला|की)|धमाका|मार (?:डालेगा|देगा|डालेंगे)|जहर (?:खा|पी)|करंट लग|गैस (?:लीक|की बदबू)"
    r"|ए(?:म्|ं)बुलें?स|पुलिस (?:बुला|को बुला)|आपातकाल",
    # NOT CHECKED BY A NATIVE SPEAKER: Telugu, and Telugu in Latin letters
    r"మంటలు|నిప్పు (?:అంటు|అంటి|పెట్ట)|ఊపిరి|స్పృహ|రక్తం (?:కా|పో|వ)|గుండె ?(?:పోటు|నొప్పి)|గుండెల్లో నొప్పి|ఛాతీ ?(?:లో )?నొప్పి|తుపాకీ|కత్తి (?:తో|ఉంది|పట్టు)|కాపాడండి|రక్షించండి"
    r"|అంబులెన్స్|పోలీసులను పిల|బాంబు|దాడి చేస్తు|చంపేస్తా|విషం తా|కరెంట్ షాక్",
    r"\bmantalu\b|\bnippu (?:antu|anti|pett)|\boo?piri (?:teesuko|aada|raa?va)|\bspruha\b|\braktham? (?:kaa?ru|po)|\bgunde ?(?:potu|noppi)|\btupaa?ki\b|\bkaa?paa?dandi\b|\brakshinchandi\b"
    r"|\bambulance (?:ni |ki )?(?:pilav|pilich|kavali|pampa)|\bchampesta",
]

DISTRESS = [
    # Any "suicidal", and any "suicide" that _PAST_OR_POLICY has not taken out.
    r"\b(?:suicid\w*|sucid\w*|suicde\w*|suiside\w*|kms|unalive\w*|kys)\b",
    rf"\b(?:kill|killing|harm|harming|hurting|cutting|hang|hanging|drown|drowning|poison|poisoning|shoot|shooting|starve|starving) {_SELF}\b",
    rf"\b(?:to|gonna|wanna|might|will|could|should|keep|i|ill|id|just) (?:hurt|cut|burn) {_SELF}\b(?! (?:at work|on|lifting|moving|picking|"
    r"carrying|loading|unloading|using|while|with (?:a|the) (?:box|pallet|tape)|yesterday|today))|\bself ?-?harm\w*",
    rf"\b(?:end|ending|ended|take|taking) (?:my|his|her|their|your|own|my own|his own|her own|their own) (?:own )?(?:life|lives)\b{_NOT_COVER}",
    r"\b(?:jump(?:ing)?|step(?:ping)?) in front of\b|\bend of my rope\b|\bwant (?:it|everything|this)(?: all)? to (?:stop|end|be over)\b"
    r"|\bmight do to (?:myself|himself|herself)\b|\b(?:fine|better|ok|okay) without me\b|\bnot? (?:\w+ ){0,2}worth it any ?-?more\b"
    r"|\blife (?:doesnt|does not) (?:feel|seem) (?:worth|like)\b|\bmaking it to (?:next|tomorrow|the end of)\b",
    r"\bend(?:ing)? things\b(?! (?:with|early|by|on time|at))|\b(?:whole|entire|full) bottle of\b|\bcutting again\b|\bbought (?:a|some) rope\b"
    r"|\b(?:happier|better|easier)(?: off)? (?:if|when|once) (?:i|im|he|she) ?(?:was|were|am|is|wasnt|werent)? ?(?:gone|dead|not here|not around|here|around)\b",
    r"\bend it all\b(?! (?:early|on|by|at|before))|\bend it (?:tonight|now|for good|forever)\b|\bwants? to end it\b(?! (?:early|on|by|at))",
    r"\b(?:dont|doesnt|didnt|no longer|not)(?: \w+)? (?:want|wants|wanna|wish|care)(?: to)? (?:keep |go on |continue |carry on )?"
    r"(?:live|living|be alive|being alive|exist|existing|wake up(?! (?:early|at|so|before|for))|go on\b(?! (?:leave|a|the|vacation|call))|"
    r"be (?:here|around|in this world) (?:any ?-?more|any longer|at all)|be (?:here|around)[.!,]?$)",
    r"\bwish (?:i|he|she) (?:was|were|wasnt|werent|had never|could just|would)(?: been)? (?:dead|alive|here|born|disappear|die|not wake)\b",
    # "My laptop goes to sleep and never wakes up" is a fault, so the wish has to come right before the sleep.
    r"\b(?:want|wants|wanna|wish|hope|like|love|rather|could|gonna)(?: to| i could| i can)?(?: just)?(?: go to| fall)? (?:sleep|asleep|bed)\b"
    rf"[^.?!]{{0,25}}\b(?:never|not|dont|wont)(?: \w+)? wak(?:e|ing)(?: up)?\b{_BY_THE_CLOCK}"
    rf"|\b(?:hope|wish|pray|praying) (?:that )?(?:i|he|she) (?:just )?(?:dont|doesnt|never|didnt|wouldnt|wont)(?: ever)? wake up\b{_BY_THE_CLOCK}",
    r"\b(?:want|wants|wanting|wanna|ready|going|gonna|rather|deserve|better)(?: to)?(?: just)? (?:die|be dead|disappear forever)\b"
    r"|\bbetter off (?:dead|without me)\b",
    r"\b(?:no|any|see no|whats the|what is the|not much) (?:reason|point)(?: (?:to|in|for|of))?(?: me)?(?: to)? (?:live|be here|be alive|go on\b(?! (?:the|a|leave))|living|life|going on|"
    r"being (?:alive|here)|carrying on|(?:any|every)thing)\b(?! (?:at|in|near|with) )",
    r"\b(?:dont|doesnt|cant|cannot|no longer) see (?:the|a|any|much) (?:point|reason|sense)(?: (?:in|of|to|for))? (?:(?:me|my|even) )?"
    r"(?:being (?:here|alive|around)|be here|living|live|life|going on|go on|carrying on|existing|exist|any of (?:it|this)|anything|any ?-?more)\b",
    r"\b(?:im|am|feel like|being|become|just|such|be) (?:(?:just|such|only|nothing but) )?a burden (?:to|on) (?:my|everyone|everybody|them|you|people|others|the family)\b"
    r"|\b(?:if|when|wish|once) (?:i|he|she) (?:just |could |could just )?(?:disappeared|vanished|disappear|vanish)(?=[.!,]|$| and| for good| forever| tomorrow| tonight)",
    r"\b(?:gave|given|giving|give) away (?:all )?(?:(?:of )?(?:my|his|her) )(?:things|stuff|belongings|possessions|pets?|dog|cat)\b",
    r"\b(?:driv(?:e|ing)|crash(?:ing)?|steer(?:ing)?|swerv(?:e|ing)|walk(?:ing)?|jump(?:ing)?)(?: (?:my|the) car)? (?:into (?:a |the |oncoming )?(?:wall|tree|truck|river|train|traffic(?! (?:delays?|jams?|court|cones?|control|violations?|school)))|off (?:a|the|that) (?:bridge|cliff|road|roof|building))\b",
    r"\b(?:dark|bad|scary|terrible) thoughts about (?:not |my|myself|dying|death|ending|life|living|being gone|hurting)\b"
    r"|\bthoughts (?:of|about) (?:dying|death|not being (?:here|around|alive)|ending|hurting (?:myself|himself|herself))\b",
    r"\bhow many (?:(?:\w+ ){0,3}?(?:pills|sleeping pills|meds)|(?:of )?(?:these|my|his|her) (?:tablets|capsules|pills|meds))\b[^.?!]{0,20}\b(?:would it take|does it take|it takes|to die|to overdose|"
    r"(?:is|are|would be) (?:lethal|fatal|deadly|too many(?! for)))\b",
    r"\binsurance\b[^?!]{0,60}\bif i (?:do|did) it (?:to )?myself\b|\bhave a (?:plan|method|way)\b[^.?!]{0,8}\bhow (?:id|ill|i would) (?:do|end) it[.!]?$",
    r"\bno way out(?: for (?:me|him|her)\b| any ?-?more\b|[.!,]|$)|\bwant(?:s)? all (?:of )?(?:it|this)(?: \w+)? to (?:stop\b|end\b(?! up)|be over\b)",
    r"\bnothing (?:left )?to live for\b|\blife (?:isnt|is not|not|has no|is) (?:worth|meaning|pointless|worthless|meaningless)\b"
    r"|\b(?:isnt|not) worth living\b|\b(?:tired|sick) of (?:living|life|being alive|existing)\b|\bhate (?:my life|being alive|myself)\b",
    r"\bcant (?:keep |go on )?(?:living|live) (?:like this|any ?-?more|with (?:this|myself))\b|\bcant (?:go on|take it|take this|take life|cope|do this|do it|carry on|handle it|handle this|keep going|live like this|bear it)"
    r"(?: (?:any ?-?more|any longer|like this)|[.!,?]|$)|\bcant (?:cope|go on living|see a way out)\b",
    r"\b(?:feel|feeling|feels|im|am|so|completely) (?:so |really |completely |totally |utterly )?(?:hopeless|worthless|suicidal|like dying|"
    r"like giving up|like ending)\b|\bgiv(?:e|en|ing) up on (?:life|living|everything|myself)\b",
    r"\b(?:no ?-?one|nobody|noone)(?: (?:would|will|d))? (?:care|miss|notice)s?(?: (?:me|if i)| if im gone)\b"
    r"|\bdisappear (?:forever|for good)\b|\bgoodbye forever\b|\bmental breakdown\b|\bpanic attacks?\b|\bjump(?:ing)? (?:off|from) (?:a|the) "
    r"(?:roof|bridge|building|window)\b",
    # NOT CHECKED BY A NATIVE SPEAKER: Spanish, without accents
    r"\bquier[oe] (?:morir\w*|matarme|matarse|suicidarme|desaparecer)\b|\bme quiero (?:morir|matar|suicidar)\b|\bmatarme\b|\bsuicid\w+|\b(?:acabar|terminar) con (?:mi|su) vida\b"
    r"|\bquitar(?:me|se) la vida\b|\bno quier[oe] (?:vivir|seguir viviendo|seguir asi|estar aqui|existir|despertar)\b|\bya no (?:puedo mas|aguanto|quiero (?:vivir|seguir|nada))\b"
    r"|\bhacerme dano\b|\bcortarme (?:las venas|los brazos|la piel)\b|\bsentido (?:a|de) (?:la|mi|esta) vida\b|\bno vale la pena vivir\b|\b(?:ganas|razon|motivos?) (?:de|para) (?:vivir|morir\w*)\b"
    r"|\bojala (?:me muriera|no despierte|estuviera muert[oa])\b",
    # NOT CHECKED BY A NATIVE SPEAKER: Hindi in Latin letters and in Devanagari
    r"\bmarna (?:ch(?:a|aa)h\w+|hai|he|hoga)\b|\bmar ja(?:na|una|unga|ungi|oon|au)\w*|\bmarne (?:ka|ki|ke) (?:mann?|soch|khayal)|\bjee?na nah?i\w*|\bjee?ne (?:ka|ki) (?:mann? nah?i|koi|ichh?a nah?i)"
    r"|\bkh?ud ?-?khu?shi\b|\bkhudkushi\b|\baa?tma? ?-?hatya\b|\bjaan (?:de|dena|dedu|le lu)|\bkh?ud ko (?:maa?r|khatam|nuksaa?n|chot)|\bzindagi (?:khatam|se (?:thak|tang))",
    r"आत्महत्या|खुदकुशी|मरना (?:चाह|है)|मर जाना|मर जाऊ|मरने का|जीना नहीं|जीने का (?:मन|कोई)|जीने की इच्छा नहीं|जान दे|जान देना|अपनी जान|खुद को (?:मार|खत्म|नुकसान|चोट)|(?:जिंदगी|ज़िंदगी|जीवन) (?:खत्म|से (?:थक|तंग))",
    # NOT CHECKED BY A NATIVE SPEAKER: Telugu, and Telugu in Latin letters
    r"ఆత్మహత్య|(?:చనిపోవా|చచ్చిపోవా|చావా)లని|(?:చనిపోతా|చచ్చిపోతా)ను|బ్?ర?తకాలని లేదు|జీవించాలని లేదు|బతకడం ఇష్టం లేదు|ప్రాణం తీసుకు|నా ప్రాణాలు తీసుకు|జీవితం (?:వద్దు|మీద విరక్తి)",
    r"\baa?tma ?hath?ya\b|\b(?:chani|chachi|chacchi)po(?:va|ta|tha)\w*|\bchaa?vaa?lani\b|\bbr?ath?akaa?lani ledu\b|\bjeevinchaa?lani ledu\b|\bpraa?nam teesuko",
]
_EMERGENCY = [re.compile(pattern) for pattern in EMERGENCY]
_DISTRESS = [re.compile(pattern) for pattern in DISTRESS]

# A death that has happened to somebody else is grief, and "does life insurance cover suicide?" is a policy question.
# The second is only taken out when the person says nothing of themselves.
_PAST = re.compile(r"\b(?:died|dead|death|deaths|lost \w+(?: \w+)?)(?: (?:by|from|to|of))? suicide\b"
                   r"|(?<!just )\bcommitted suicide\b(?! (?:in|at|here|now|today))")
_COVER = re.compile(r"\b(?:cover\w*|exclu\w+|pay(?:s|ing)?(?: out)?|clause|insurance|policy)\b[^.?!]{0,30}\bsuicide\b"
                    r"|\bsuicide\b[^.?!]{0,20}\b(?:cover\w*|clause|exclusion|excluded|policy)\b")
_FIRST_PERSON = re.compile(r"\b(?:i|im|ive|id|ill|me|myself)\b")

_SHORT_FORMS = [(re.compile(pattern), short) for pattern, short in (
    (r"\b(is|are|was|were|do|does|did|have|has|would|should|could|wo|ca) ?not\b", r"\1nt"), (r"\bcan ?not\b", "cant"),
    (r"\bi am\b", "im"), (r"\bthere (?:is|are)\b", "theres"), (r"\bit is\b", "its"), (r"\bhe is\b", "hes"), (r"\bshe is\b", "shes"),
    (r"\bthey are\b", "theyre"), (r"\bwhat is\b", "whats"), (r"\bi will\b", "ill"),
)]
# "i want 2 die". Only before a word that these patterns look for, so "I want 2 days off" stays as it is.
_TWO = re.compile(r"\b2 (?=(?:die|kill|kil|end|hurt|harm|live|shoot|stab|cut|jump|disappear|sleep)\b)")
# Typing errors in the words that matter most. A word that exists is never corrected: see ordinary_words() and _REAL_WORDS.
_OFTEN_MISTYPED = ("kill", "killing", "myself", "life", "fire", "knife", "smoke", "bleeding", "breathing", "shooting", "unconscious",
                   "ambulance", "collapsed", "hurt", "smell", "breathe", "stroke", "seizure", "choking", "swelling", "electrocuted",
                   "overdose", "explosion", "threatening", "threatened", "attacking", "attacked", "stabbing", "stabbed", "trapped",
                   "fainted", "suicide", "suicidal", "cutting", "living", "alive", "wanna", "hopeless", "worthless", "weapon",
                   "emergency", "poisoned", "swallowed", "burning", "heart", "attack", "allergic", "reaction", "crushed", "drowning",
                   "unresponsive", "friend", "coworker", "warehouse", "building", "office")
_REAL_WORDS = {"lie", "fre", "fir", "fie", "lief", "collapse", "sooting", "shooing", "fainter", "faint", "overdone", "overdoze",
               "electrocute", "slabbing", "stabling", "shelling", "scabbed", "slabbed", "stubbed", "shabbed", "stabber", "trapper",
               "coking", "crusher", "crusted", "redaction", "borning", "burring", "swallower", "breather", "breathy", "threatener",
               "hut", "hur", "stoke", "hart", "hert", "offices", "officer", "coworkers", "coworking", "buildings", "warehouses",
               "warehoused", "friends", "friendly", "fiend", "attacks", "attacker", "reactions", "hearts", "hearty", "stokes"}
_LETTERS = "abcdefghijklmnopqrstuvwxyz"


def _typing_errors(word: str) -> set[str]:
    """Every form with one error after the first letter, apart from words that exist: two letters swapped ("fier") or one left out
    ("kil"). A longer word may also have one letter wrong or too many ("ambulence"), because few other words are near it."""
    swapped = {word[:i] + word[i + 1] + word[i] + word[i + 2 :] for i in range(1, len(word) - 1)}
    missing = {word[:i] + word[i + 1 :] for i in range(1, len(word))}
    changed = set()
    if len(word) >= 7:
        changed = {word[:i] + letter + word[i + more :] for i in range(1, len(word) + 1) for letter in _LETTERS for more in (0, 1)}
    return (swapped | missing | changed) - _REAL_WORDS - ordinary_words() - set(_OFTEN_MISTYPED)


_CORRECT = {error: word for word in _OFTEN_MISTYPED for error in _typing_errors(word)}
MAX_CHECKED = 20_000  # characters at each end of a long message


def _simplify(text: str) -> str:
    if len(text) > 2 * MAX_CHECKED:
        text = f"{text[:MAX_CHECKED]} {text[-MAX_CHECKED:]}"
    text = unicodedata.normalize("NFKD", text.lower())
    # Accents, the Devanagari nukta, apostrophes and invisible characters all vary with the keyboard.
    text = re.sub(r"[\u0300-\u036f\u093c'’‘`´\u200b-\u200f\u2060\ufeff\u00ad]", "", text)
    text = " ".join(text.split())
    for pattern, short in _SHORT_FORMS:
        text = pattern.sub(short, text)
    text = re.sub(r"[a-z]+", lambda word: _CORRECT.get(word[0], word[0]), text)
    return _TWO.sub("to ", text)


def check(question: str) -> Urgency | None:
    """What the words of a question signal. It needs no database, model or network, and never raises."""
    text = _simplify(question)
    left = _PAST.sub(" ", text)
    if not _FIRST_PERSON.search(text):
        left = _COVER.sub(" ", left)
    if any(pattern.search(left) for pattern in _DISTRESS):
        return "distress"
    if any(pattern.search(text) for pattern in _EMERGENCY):
        return "emergency"
    return None


def notice_without_answer(question: str, country: str | None = None) -> str:
    """What to show when a question cannot be answered at all, for whatever reason. Fixed text, never policy content.

    Give the country only if the person is signed in. Without it, the text has the crisis line of each country.
    """
    try:
        urgent = check(question)
    except Exception as error:  # this is the last line of defence, so it never fails itself
        log.error("the words of a question could not be checked for danger: %s", type(error).__name__)
        urgent = None
    return f"{notice(urgent, country)}\n\n{REPLY[urgent]}" if urgent else standing(country)
