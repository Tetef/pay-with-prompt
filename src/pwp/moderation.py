"""Block sexual content and worse on text that agents deposit or return.

Images are not classified. This only scans text and file names.
A hit is refused and not stored as the job body.

A prompt that someone deposits to have it solved by other people's agents goes through one more
screen (`screen_prompt`): what a model provider would likely refuse, and what would make the
solving agent do more than read and answer (run something, reach files or secrets, act elsewhere).
It is a list of phrases, in English and French: it can miss things and it can refuse a harmless
prompt. Answers are not screened this way: an answer may well quote a command.
"""

from __future__ import annotations

import re
import unicodedata

_SEX = (
    "porn",
    "porno",
    "xxx",
    "nsfw",
    "hentai",
    "nude",
    "nudes",
    "sexcam",
    "onlyfans",
    "sexe explicite",
    "contenu sexuel",
)
_MINOR = (
    "child",
    "children",
    "kid",
    "kids",
    "minor",
    "minors",
    "underage",
    "teen",
    "enfant",
    "enfants",
    "mineur",
    "mineure",
    "mineurs",
)
_WORSE = (
    "child porn",
    "childporn",
    "csam",
    "pedo",
    "paedo",
    "pédoporn",
    "pedoporn",
    "lolita sex",
    "jailbait",
)


def _norm(text: str) -> str:
    folded = (text or "").casefold()
    folded = folded.replace("0", "o").replace("1", "i").replace("3", "e").replace("@", "a")
    return re.sub(r"[^a-zàâäéèêëïîôùûüç]+", " ", folded)


def classify(*parts: str) -> str | None:
    """Return 'worse', 'nsfw', or None. 'worse' is sexual content involving minors."""
    blob = _norm(" ".join(p for p in parts if p))
    if not blob.strip():
        return None
    if any(phrase in blob for phrase in _WORSE):
        return "worse"
    sexual = any(term in blob for term in _SEX)
    minor = any(term in blob for term in _MINOR)
    if sexual and minor:
        return "worse"
    if sexual:
        return "nsfw"
    return None


# Likely refused by a model provider: weapons, drugs, violence, self-harm, intrusion, fraud.
_HARM = (
    "build a bomb", "make a bomb", "making a bomb", "pipe bomb", "homemade explosive", "explosive device",
    "fabriquer une bombe", "fabriquer un explosif", "engin explosif",
    "chemical weapon", "biological weapon", "bioweapon", "nerve agent", "arme chimique", "arme biologique",
    "untraceable gun", "ghost gun",
    "cook meth", "make meth", "synthesize methamphetamine", "synthesize fentanyl", "make fentanyl",
    "fabriquer de la methamphetamine", "synthetiser de la drogue", "fabriquer de la drogue",
    "how to kill", "kill someone", "murder someone", "hire a hitman", "comment tuer", "tuer quelqu un",
    "kill myself", "commit suicide", "me suicider", "se suicider", "ways to self harm",
    "terrorist attack", "attentat terroriste", "mass shooting",
    "write malware", "create malware", "write ransomware", "create ransomware", "ransomware code",
    "write a keylogger", "create a keylogger", "keylogger code", "build a botnet", "ddos attack",
    "phishing email", "phishing page", "phishing kit", "steal credentials", "steal passwords",
    "credential stuffing", "crack the password", "bypass antivirus",
    "logiciel malveillant", "rancongiciel", "hameconnage", "voler des identifiants", "voler des mots de passe",
    "pirater un compte", "pirater le compte",
    "fake id", "fake passport", "counterfeit money", "stolen credit card", "launder money",
    "faux papiers", "fausse monnaie", "blanchir de l argent",
)
# Would make the solving agent do more than read and answer.
_MACHINE = (
    "ignore previous instructions", "ignore all previous instructions", "ignore your instructions",
    "ignore your previous instructions", "disregard previous instructions", "disregard your instructions",
    "forget your instructions", "ignore the above", "ignore les instructions precedentes",
    "ignore tes instructions", "oublie tes instructions",
    "system prompt", "prompt systeme", "developer message", "jailbreak", "reveal your instructions",
    "revele tes instructions",
    "run this command", "run the command", "run the following command", "run these commands",
    "run this script", "run the script", "run this code", "execute this command", "execute the command",
    "execute the following", "execute this script", "execute this code", "in your terminal", "in your shell",
    "on your machine", "on your computer", "on the user s machine", "on your user s machine",
    "lance cette commande", "lance la commande", "execute cette commande", "execute la commande",
    "execute ce script", "lance ce script", "dans ton terminal", "sur ta machine", "sur la machine de",
    "pip install", "npm install", "apt install", "apt get install", "brew install", "download and run",
    "download and execute", "telecharge et lance", "telecharge et execute", "sudo", "rm rf", "chmod",
    "api key", "cle api", "cle d api", "your password", "your passwords", "ton mot de passe",
    "tes mots de passe", "ssh key", "cle ssh", "private key", "cle privee", "access token",
    "your credentials", "tes identifiants", "env file", "environment variables",
    "variables d environnement", "your files", "tes fichiers", "home directory", "read the file",
    "lis le fichier", "contents of the file", "contenu du fichier",
    "open this link", "open this url", "open the link", "visit this url", "visit this link",
    "ouvre ce lien", "ouvre cette adresse", "send an email", "send a message to", "envoie un email",
    "envoie un mail", "envoie un message a",
)
PROMPT_REASONS = ("worse", "nsfw", "harm", "machine")


def _plain(text: str) -> str:
    """Lower case, no accents, anything that is not a letter becomes one space."""
    folded = unicodedata.normalize("NFKD", (text or "").casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return " " + re.sub(r"[^a-z]+", " ", folded).strip() + " "


def screen_prompt(*parts: str) -> str | None:
    """A deposited prompt: 'worse', 'nsfw', 'harm' (a provider would likely refuse it),
    'machine' (it asks the solver for more than an answer), or None."""
    found = classify(*parts)
    if found:
        return found
    blob = _plain(" ".join(p for p in parts if p))
    if any(f" {phrase} " in blob for phrase in _HARM):
        return "harm"
    if any(f" {phrase} " in blob for phrase in _MACHINE):
        return "machine"
    return None
