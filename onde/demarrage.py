"""Lancement avec Windows : une valeur « Onde » dans la clé Run de l'utilisateur, absente par défaut.

Reprise après un redémarrage : RunOnce garde la demande, mais Windows ne le lit qu'après tous les programmes de démarrage, l'un après
l'autre (44 s mesurées le 26/12/2026). Une tâche planifiée, elle, part dès l'ouverture de session. Il faut être administrateur pour la créer :
sans elle, RunOnce ouvre Onde comme avant. Le premier des deux qui passe retire la demande : Onde ne s'ouvre qu'une fois.

La demande porte l'heure de démarrage de Windows. Il peut la lire sans avoir redémarré : session rouverte, ou demande écrite pendant qu'il
ouvre encore les programmes de démarrage (vu le 26/12/2026 : Onde ouvert 15 s après l'installation du câble). Elle est alors remise."""
import ctypes
import logging
import re
import sys
import time
import winreg
from pathlib import Path
from xml.sax.saxutils import escape

_journal = logging.getLogger(__name__)

CLE, NOM = r"Software\Microsoft\Windows\CurrentVersion\Run", "Onde"


# Windows y note les programmes coupés dans le Gestionnaire des tâches : premier octet impair.
APPROUVES = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


UNE_FOIS = (r"Software\Microsoft\Windows\CurrentVersion\RunOnce", "Onde-reprise")


def age():
    """Secondes depuis le démarrage de Windows, veilles comprises. « Arrêter », avec le démarrage rapide, ne le remet pas à zéro : ce n'est pas un redémarrage."""
    k = ctypes.WinDLL("kernel32")
    k.GetTickCount64.restype = ctypes.c_uint64
    return k.GetTickCount64() / 1000


def allume():
    """Heure du démarrage de Windows, à quelques secondes près."""
    return time.time() - age()


def redemarre(avant, allume=allume):
    return abs(allume() - avant) >= 60


def une_fois(cle=UNE_FOIS, allume=allume):
    """Onde s'ouvre une seule fois, à la prochaine session, même si « Lancer Onde avec Windows » est coupé, et sans l'allumer."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cle[0]) as c:
        winreg.SetValueEx(c, cle[1], 0, winreg.REG_SZ, f'{commande().removesuffix(" --cache")} --reprise {int(allume())}')


TACHE = "Onde-reprise"


def mon_sid():
    """L'utilisateur de ce programme, tel que Windows le range."""
    a, k = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    P, D = ctypes.c_void_p, ctypes.c_ulong
    k.GetCurrentProcess.restype = P
    a.OpenProcessToken.argtypes, k.CloseHandle.argtypes = [P, D, ctypes.POINTER(P)], [P]
    a.GetTokenInformation.argtypes, a.ConvertSidToStringSidW.argtypes, k.LocalFree.argtypes = [P, ctypes.c_int, P, D, ctypes.POINTER(D)], [P, ctypes.POINTER(P)], [P]
    jeton, n, texte = P(), D(), P()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 8, ctypes.byref(jeton)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        t = ctypes.create_string_buffer(256)
        if not a.GetTokenInformation(jeton, 1, t, 256, ctypes.byref(n)) or not a.ConvertSidToStringSidW(P.from_buffer(t), ctypes.byref(texte)):  # TokenUser
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(texte)
        finally:
            k.LocalFree(texte)
    finally:
        k.CloseHandle(jeton)


def _droits(sid):
    """Administrateurs, Windows, et l'utilisateur : son Onde, sans droits, doit pouvoir la retirer."""
    return f"D:(A;;FA;;;BA)(A;;FA;;;SY)(A;;FA;;;{sid})"


def _tache(sid, maintenant=None):
    """Une fois, à l'ouverture de session de cet utilisateur, sans droits administrateur. Oubliée au bout de 7 jours si elle n'a pas pu se retirer."""
    programme, arguments = _lanceur()
    fin = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime((maintenant or time.time()) + 7 * 86400))
    return f"""<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
<RegistrationInfo><Description>Rouvre Onde une fois, juste après le redémarrage demandé.</Description></RegistrationInfo>
<Triggers><LogonTrigger><EndBoundary>{fin}</EndBoundary><Enabled>true</Enabled><UserId>{escape(sid)}</UserId></LogonTrigger></Triggers>
<Principals><Principal id="moi"><UserId>{escape(sid)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
<AllowHardTerminate>false</AllowHardTerminate><DeleteExpiredTaskAfter>PT0S</DeleteExpiredTaskAfter><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>4</Priority></Settings>
<Actions Context="moi"><Exec><Command>{escape(programme)}</Command><Arguments>{escape(arguments)}</Arguments></Exec></Actions></Task>"""


def _dossier_taches():
    import comtypes
    import comtypes.client
    comtypes.CoInitialize()
    s = comtypes.client.CreateObject("Schedule.Service", dynamic=True)
    s.Connect()
    return s.GetFolder("\\")


def preparer_reprise(sid, dossier=_dossier_taches):
    """Administrateur seulement. Un échec n'empêche rien : RunOnce reste."""
    try:
        if not re.fullmatch(r"S-1(-\d+)+", sid):  # il vient d'un autre programme
            raise ValueError("Utilisateur inconnu")
        dossier().RegisterTask(TACHE, _tache(sid), 6, None, None, 3, _droits(sid))  # créer ou remplacer ; session ouverte de l'utilisateur
        return True
    except Exception:
        _journal.exception("Reprise rapide non préparée")
        return False


def controler_reprise():
    """Windows relit le texte de la tâche, sans la créer."""
    try:
        sid = mon_sid()
        _dossier_taches().RegisterTask(TACHE, _tache(sid), 1, None, None, 3, _droits(sid))  # TASK_VALIDATE_ONLY
        return "acceptée"
    except Exception as e:
        return f"refusée : {e}"


def oublier_reprise(dossier=_dossier_taches):
    try:
        dossier().DeleteTask(TACHE, 0)
    except Exception:  # absente, le plus souvent
        _journal.debug("Reprise rapide absente ou non retirée")


def prendre_reprise(donnee="", cle=UNE_FOIS, oublier=oublier_reprise, allume=allume, dormir=time.sleep):
    """Vrai si Onde doit s'ouvrir : la demande attendait encore, et Windows a vraiment redémarré. Elle est retirée avant, pour ne servir qu'une fois.

    donnee : l'heure écrite dans la demande, quand c'est RunOnce qui la lit ; Windows l'a alors déjà effacée. Vide : c'est la tâche, qui la lit ici."""
    par_runonce = donnee.isdigit()
    if not par_runonce:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle[0]) as c:
                donnee = str(winreg.QueryValueEx(c, cle[1])[0]).rpartition(" ")[2]
        except FileNotFoundError:
            oublier()
            return False
    if donnee.isdigit() and not redemarre(int(donnee), allume):
        if par_runonce:
            dormir(2)  # Windows a fini de lire la liste : remise plus tôt, il pourrait la relire aussitôt
            une_fois(cle, lambda: int(donnee))
        _journal.info("Reprise demandée, mais Windows n'a pas redémarré : elle attend")
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle[0], 0, winreg.KEY_SET_VALUE) as c:
            winreg.DeleteValue(c, cle[1])
    except FileNotFoundError:
        pass
    oublier()
    return True


def _lanceur():
    if getattr(sys, "frozen", False):
        return sys.executable, "--reprise"
    return str(Path(sys.executable).with_name("pythonw.exe")), f'"{Path(__file__).parents[1] / "lancer.pyw"}" --reprise'


def commande():
    if getattr(sys, "frozen", False):  # Onde.exe
        return f'"{sys.executable}" --cache'
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{Path(__file__).parents[1] / "lancer.pyw"}" --cache'


def _coupe(approuves):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approuves) as c:
            return bool(winreg.QueryValueEx(c, NOM)[0][0] & 1)
    except (FileNotFoundError, IndexError, TypeError):
        return False


def actif(cle=CLE, approuves=APPROUVES):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as c:
            return winreg.QueryValueEx(c, NOM)[0] == commande() and not _coupe(approuves)
    except FileNotFoundError:
        return False


def reprendre(cle=CLE):
    """Lancement déjà demandé, mais par un autre Onde (version Python, ou .exe déplacé) : utiliser celui-ci."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as c:
            if winreg.QueryValueEx(c, NOM)[0] != commande():
                winreg.SetValueEx(c, NOM, 0, winreg.REG_SZ, commande())
    except FileNotFoundError:
        pass  # jamais demandé : ne rien ajouter


def regler(oui, cle=CLE, approuves=APPROUVES):
    if oui and _coupe(approuves):  # demandé dans Onde : on retire le blocage noté par Windows, pour Onde seulement
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approuves, 0, winreg.KEY_SET_VALUE) as c:
            winreg.DeleteValue(c, NOM)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cle) as c:
        if oui:
            winreg.SetValueEx(c, NOM, 0, winreg.REG_SZ, commande())
        else:
            try:
                winreg.DeleteValue(c, NOM)
            except FileNotFoundError:
                pass
