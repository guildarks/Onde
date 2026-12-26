"""Jeux connus pour envoyer du 7.1 : Onde propose le surround quand l'un d'eux se lance.

Windows ne dit pas si un jeu sait faire du 7.1 : la sortie a toujours les mêmes canaux, que le jeu les remplisse ou non. D'où cette
petite liste, vérifiée jeu par jeu, et jamais « peut-être ». Un jeu en 5.1, en Dolby Atmos seulement ou sans source n'y est pas.
Seuls des faits sont repris, pas de texte ni de base. Un nom de programme trop courant (« ds.exe ») n'y est pas non plus.
Ce qu'Onde constate sur ce PC passe avant : voir Surround._constater.
"""
_W = "https://www.pcgamingwiki.com/wiki/"
# Jeu, programmes, source.
_LISTE = (
    ("Control", ("control_dx11.exe", "control_dx12.exe"), _W + "Control"),
    ("Apex Legends", ("r5apex.exe", "r5apex_dx12.exe"), _W + "Apex_Legends"),
    ("Darksiders II", ("darksiders2.exe",), _W + "Darksiders_II:_Deathinitive_Edition"),
    ("Dead Island 2", ("deadisland-win64-shipping.exe",), "Essayé avec Onde : 7.1 reçu"),
    ("Diablo IV", ("diablo iv.exe",), _W + "Diablo_IV"),
    ("Dying Light", ("dyinglightgame.exe",), _W + "Dying_Light"),
    ("Dying Light 2", ("dyinglightgame_x64_rwdi.exe",), _W + "Dying_Light_2_Stay_Human"),
    ("Elden Ring", ("eldenring.exe",), _W + "Elden_Ring"),
    ("Fallout 4", ("fallout4.exe",), _W + "Fallout_4"),  # 7.0 : les sept directions, sans caisson
    ("Far Cry 5", ("farcry5.exe",), _W + "Far_Cry_5"),
    ("Far Cry 6", ("farcry6.exe",), _W + "Far_Cry_6"),
    ("Fortnite", ("fortniteclient-win64-shipping.exe",), _W + "Fortnite"),
    ("Ghost of Tsushima", ("ghostoftsushima.exe",), _W + "Ghost_of_Tsushima_Director's_Cut"),
    ("God of War", ("gow.exe",), _W + "God_of_War"),
    ("Hunt: Showdown 1896", ("huntgame.exe",), "https://huntshowdown.com/news/how-to-check-your-audio-settings-in-hunt-showdown"),
    ("Marvel's Spider-Man Remastered", ("spider-man.exe",), _W + "Marvel's_Spider-Man_Remastered"),
    ("Phasmophobia", ("phasmophobia.exe",), _W + "Phasmophobia"),
    ("Rainbow Six Siege", ("rainbowsix.exe", "rainbowsix_vulkan.exe"), _W + "Tom_Clancy's_Rainbow_Six_Siege"),
    ("Returnal", ("returnal-win64-shipping.exe",), _W + "Returnal"),
    ("Shadow of the Tomb Raider", ("sottr.exe",), _W + "Shadow_of_the_Tomb_Raider"),
    ("Star Wars Jedi: Fallen Order", ("swgame-win64-shipping.exe",), _W + "Star_Wars_Jedi:_Fallen_Order"),
    ("The Division 2", ("thedivision2.exe",), _W + "Tom_Clancy's_The_Division_2"),
    ("The Witcher 3", ("witcher3.exe",), _W + "The_Witcher_3:_Wild_Hunt"),
)
JEUX = {exe: nom for nom, programmes, _ in _LISTE for exe in programmes}
