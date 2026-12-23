<#
Rendre le son : sauve l'état du son, puis le remet à l'identique. N'a besoin ni d'Onde ni de Python.

  -Sauver       écrit la sauvegarde dans -Dossier (lecture seule partout ailleurs)
  (rien)        remet l'état sauvegardé, relit tout et dit si c'est identique
                Equalizer APO n'est plus installé : remet seulement les effets d'origine de Windows
  -Registre     étape interne, lancée avec l'accord administrateur : registre et service audio seulement
  -RacineEssai  faux registre, sous HKCU : ni accord administrateur, ni service audio, ni vraie clé
#>
param(
    [Parameter(Mandatory = $true)][string]$Dossier,
    [switch]$Sauver, [switch]$Registre, [switch]$SansReglages, [switch]$Oui,
    [string]$Sortie, [string]$Micro, [string]$Reglages, [string]$RacineEssai,
    [string]$Fermer = 'Onde-fermer', [string]$Verrou = 'Onde-instance-unique', [string]$Nom = 'Onde', [int]$Attente = 15
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2

$AUDIO = 'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio'
$APO = 'SOFTWARE\EqualizerAPO'
$MINE = 'config.txt', 'onde.txt', 'onde-micro.txt'
$ETAGES = 1, 2, 5, 6, 7 | ForEach-Object { "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},$_" }
$FILTRES = '{EACD2258-FCAC-4FF4-B36D-419E924A6D79}', '{EC1CC9CE-FAED-4822-828A-82A81A6F018F}'  # ceux d'Equalizer APO
$GUID = '^\{[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}$'
$LIBELLES = @{ Render = 'Sortie'; Capture = 'Micro' }
$script:lignes = New-Object Collections.ArrayList

if ($RacineEssai) {
    $ruche = [Microsoft.Win32.RegistryKey]::OpenBaseKey('CurrentUser', 'Registry64')
    $PREFIXE = "$RacineEssai\"; $AUDIO = "$PREFIXE$AUDIO"; $APO = "$PREFIXE$APO"
} else {
    $PREFIXE = ''
    $ruche = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', 'Registry64')
}

function Dire($texte, $couleur = 'Gray') { [void]$script:lignes.Add($texte); Write-Host $texte -ForegroundColor $couleur }

function Lire-Valeurs($chemin) {
    # $null : la clé n'existe pas. Sinon un tableau, peut-être vide.
    $cle = $ruche.OpenSubKey($chemin)
    if ($null -eq $cle) { return $null }
    try {
        $r = @(foreach ($n in $cle.GetValueNames()) {
            $type = [string]$cle.GetValueKind($n)
            $v = $cle.GetValue($n, $null, 'DoNotExpandEnvironmentNames')
            if ($type -in 'Binary', 'None', 'Unknown') { $v = [Convert]::ToBase64String([byte[]]$v) }
            elseif ($type -eq 'MultiString') { $v = [string[]]$v }
            else { $v = [string]$v }
            [pscustomobject]@{ nom = $n; type = $type; valeur = $v }
        })
        return , $r
    } finally { $cle.Close() }
}

function Lire-Sous($chemin, $sous = '') {
    # Les sous-clés, à tous les niveaux : réglages des effets de Windows.
    $cle = $ruche.OpenSubKey("$chemin$sous")
    if ($null -eq $cle) { return }
    try { $noms = $cle.GetSubKeyNames() } finally { $cle.Close() }
    foreach ($n in $noms) {
        [pscustomobject]@{ chemin = "$sous\$n"; valeurs = Lire-Valeurs "$chemin$sous\$n" }
        Lire-Sous $chemin "$sous\$n"
    }
}

function Texte-Valeur($v) { "$($v.nom.ToLowerInvariant())`t$($v.type)`t$(@($v.valeur) -join "`n")" }

function Pareil($a, $b) {
    # Clé absente et clé vide se valent : une clé n'est jamais supprimée, seulement vidée.
    $x = @($a | Where-Object { $_ } | ForEach-Object { Texte-Valeur $_ } | Sort-Object)
    $y = @($b | Where-Object { $_ } | ForEach-Object { Texte-Valeur $_ } | Sort-Object)
    return ($x -join "`0") -ceq ($y -join "`0")
}

function Ecrire-Valeurs($chemin, $cible) {
    # Valeur par valeur, et seulement celles qui diffèrent. Ne supprime jamais une clé.
    $cible = @($cible | Where-Object { $_ })
    if (Pareil $cible (Lire-Valeurs $chemin)) { return }
    if ($null -eq (Lire-Valeurs $chemin)) { $ruche.CreateSubKey($chemin).Close() }
    # Un administrateur n'a que ces droits sur les clés audio : demander plus serait refusé.
    $cle = $ruche.OpenSubKey($chemin, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree,
        [Security.AccessControl.RegistryRights]'SetValue, ReadKey')
    try {
        $garder = @($cible | ForEach-Object { $_.nom })
        foreach ($n in $cle.GetValueNames()) { if ($garder -notcontains $n) { $cle.DeleteValue($n) } }
        $toutes = Lire-Valeurs $chemin
        $avant = @{}; foreach ($v in @($toutes)) { if ($v) { $avant[$v.nom] = Texte-Valeur $v } }
        foreach ($v in $cible) {
            if ($avant[$v.nom] -ceq (Texte-Valeur $v)) { continue }
            $d = switch ($v.type) {
                'DWord' { [BitConverter]::ToInt32([BitConverter]::GetBytes([int64]$v.valeur), 0) }
                'QWord' { [int64]$v.valeur }
                'MultiString' { , [string[]]@($v.valeur) }
                { $_ -in 'Binary', 'None', 'Unknown' } { , [Convert]::FromBase64String($v.valeur) }
                default { [string]$v.valeur }
            }
            $cle.SetValue($v.nom, $d, [Microsoft.Win32.RegistryValueKind]$v.type)
        }
    } finally { $cle.Close() }
}

function Lire-Chaine($chemin, $n) {
    $toutes = Lire-Valeurs $chemin
    foreach ($v in @($toutes)) { if ($v -and $v.nom -eq $n) { return $v.valeur } }
}

function Empreinte($fichier) {
    $h = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($h.ComputeHash([IO.File]::ReadAllBytes($fichier))).Replace('-', '').ToLowerInvariant() } finally { $h.Dispose() }
}

function Sauver-Fichiers($source, $noms, $vers) {
    [void][IO.Directory]::CreateDirectory($vers)
    , @(foreach ($n in $noms) {
        $f = [IO.Path]::Combine($source, $n)
        if ([IO.File]::Exists($f)) {
            [IO.File]::Copy($f, [IO.Path]::Combine($vers, $n), $true)
            [pscustomobject]@{ nom = $n; sha256 = Empreinte ([IO.Path]::Combine($vers, $n)) }
        } else { [pscustomobject]@{ nom = $n; sha256 = $null } }
    })
}

function Sauver-Etat($vers, $appareils, $dossierReglages) {
    [void][IO.Directory]::CreateDirectory($vers)
    $config = Lire-Chaine $APO 'ConfigPath'
    $etat = [ordered]@{ version = 2; date = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'); config = $null; reglages = $null; appareils = @() }
    if ($config -and [IO.Directory]::Exists($config)) {
        $etat.config = [ordered]@{ dossier = $config; fichiers = Sauver-Fichiers $config $MINE ([IO.Path]::Combine($vers, 'config')) }
    }
    if ($dossierReglages) {
        $noms = @(); if ([IO.Directory]::Exists($dossierReglages)) { $noms = @([IO.Directory]::GetFiles($dossierReglages, '*.json') | ForEach-Object { [IO.Path]::GetFileName($_) }) }
        $etat.reglages = [ordered]@{ dossier = $dossierReglages; fichiers = Sauver-Fichiers $dossierReglages $noms ([IO.Path]::Combine($vers, 'reglages')) }
    }
    $etat.appareils = @(foreach ($a in $appareils) {
        $base = "$AUDIO\$($a.famille)\$($a.guid)"
        if ($null -eq (Lire-Valeurs $base)) { throw "$($LIBELLES[$a.famille]) introuvable dans Windows : $($a.guid)" }
        [pscustomobject]@{ famille = $a.famille; guid = $a.guid
            nom = [string](Lire-Chaine "$base\Properties" '{a45c254e-df1c-4efd-8020-67d146a850e0},2')
            fx = Lire-Valeurs "$base\FxProperties"; sous = @(Lire-Sous "$base\FxProperties"); apo = Lire-Valeurs "$APO\Child APOs\$($a.guid)" }
    })
    $f = [IO.Path]::Combine($vers, 'sauvegarde.json')
    [IO.File]::WriteAllText($f, (ConvertTo-Json $etat -Depth 12), (New-Object Text.UTF8Encoding $false))
    [IO.File]::WriteAllText("$f.sha256", (Empreinte $f))
}

function Lire-Sauvegarde($de) {
    # Tout est contrôlé avant la première écriture.
    $f = [IO.Path]::Combine($de, 'sauvegarde.json')
    if (-not [IO.File]::Exists($f)) { throw "Sauvegarde introuvable : $f" }
    if ((Empreinte $f) -ne [IO.File]::ReadAllText("$f.sha256").Trim()) { throw 'La sauvegarde est abîmée (empreinte différente).' }
    $s = ConvertFrom-Json ([IO.File]::ReadAllText($f))
    if ($s.version -ne 2) { throw 'Sauvegarde faite par une autre version.' }
    foreach ($g in 'config', 'reglages') {
        if ($null -eq $s.$g) { continue }
        foreach ($x in @($s.$g.fichiers)) {
            if ($x.nom -ne [IO.Path]::GetFileName($x.nom)) { throw "Nom de fichier refusé : $($x.nom)" }
            if ($x.sha256 -and (Empreinte ([IO.Path]::Combine($de, $g, $x.nom))) -ne $x.sha256) { throw "La copie de $($x.nom) est abîmée." }
        }
    }
    foreach ($a in @($s.appareils)) {
        if ($a.famille -notin 'Render', 'Capture' -or $a.guid -notmatch $GUID) { throw 'Appareil refusé dans la sauvegarde.' }
        foreach ($x in @($a.sous)) { if ($x -and $x.chemin -notmatch '^(\\[^\\]+)+$') { throw 'Sous-clé refusée dans la sauvegarde.' } }
    }
    return $s
}

function Apo-Present {
    # Son fichier ne suffit pas : après sa désinstallation, il peut rester là jusqu'au redémarrage. Windows doit aussi le connaître.
    $d = Lire-Chaine $APO 'InstallPath'
    if (-not $d -or -not [IO.File]::Exists([IO.Path]::Combine($d, 'EqualizerAPO.dll'))) { return $false }
    foreach ($g in $FILTRES) {
        if ($null -eq (Lire-Valeurs "${PREFIXE}SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\$g")) { return $false }
        $dll = Lire-Chaine "${PREFIXE}SOFTWARE\Classes\CLSID\$g\InprocServer32" ''
        if (-not $dll -or -not [IO.File]::Exists([Environment]::ExpandEnvironmentVariables($dll).Trim('"'))) { return $false }
    }
    return $true
}

function Sans-Apo($valeurs) {
    # Dernier filtre : jamais une valeur qui renvoie vers Equalizer APO quand il n'est plus là.
    @($valeurs | Where-Object { $_ -and -not ("$(@($_.valeur) -join ' ')" -match ($FILTRES -join '|').Replace('{', '\{').Replace('}', '\}')) })
}

function Cible($a, $apoPresent) {
    # Ce qu'il faut retrouver. Equalizer APO parti : l'état d'avant lui, noté dans sa propre clé, pour que le son sorte.
    if ($apoPresent) { return @{ fx = $a.fx; apo = $a.apo } }
    if ($null -eq $a.apo) { return @{ fx = Sans-Apo $a.fx; apo = $null } }
    $orig = @{}; foreach ($v in @($a.apo)) { $orig[$v.nom] = $v.valeur }
    if (@($ETAGES | Where-Object { $orig[$_] -eq '!KEY' }).Count) { return @{ fx = $null; apo = $null } }
    $fx = @($a.fx | Where-Object { $_ -and $ETAGES -notcontains $_.nom })
    foreach ($e in $ETAGES) {
        if ($orig[$e] -and $orig[$e] -ne '!VALUE') { $fx += [pscustomobject]@{ nom = $e; type = 'String'; valeur = $orig[$e] } }
    }
    return @{ fx = Sans-Apo $fx; apo = $null }
}

function Nommer($a) { if ($a.nom) { "$($LIBELLES[$a.famille]) « $($a.nom) »" } else { $LIBELLES[$a.famille] } }
function Existe($a) { $null -ne (Lire-Valeurs "$AUDIO\$($a.famille)\$($a.guid)") }

function Sous-Cibles($a, $apoPresent) {
    # Sous-clés sauvées, puis celles apparues depuis (à vider). « Volatile » est l'état du moment de Windows : sauvé, jamais remis.
    $fx = "$AUDIO\$($a.famille)\$($a.guid)\FxProperties"
    $connues = @($a.sous | Where-Object { $_ })
    $noms = @($connues | ForEach-Object { $_.chemin })
    $connues + @(Lire-Sous $fx | Where-Object { $noms -notcontains $_.chemin } | ForEach-Object { [pscustomobject]@{ chemin = $_.chemin; valeurs = @() } }) |
        Where-Object { $_.chemin -notmatch '\\Volatile(\\|$)' } | ForEach-Object { [pscustomobject]@{ chemin = "$fx$($_.chemin)"; valeurs = $(if ($apoPresent) { $_.valeurs } else { Sans-Apo $_.valeurs }) } }
}

function Rendre-Registre($s) {
    $present = Apo-Present
    foreach ($a in @($s.appareils)) {
        if (-not (Existe $a)) { continue }
        $c = Cible $a $present
        # Un appareil refusé ne doit pas empêcher l'autre d'être rendu : le contrôle final dira ce qui manque.
        try { Ecrire-Valeurs "$AUDIO\$($a.famille)\$($a.guid)\FxProperties" $c.fx } catch { Dire "  $(Nommer $a) : $($_.Exception.Message)" 'Red' }
        foreach ($x in @(Sous-Cibles $a $present)) { try { Ecrire-Valeurs $x.chemin $x.valeurs } catch { Dire "  $(Nommer $a) : $($_.Exception.Message)" 'Red' } }
        try { Ecrire-Valeurs "$APO\Child APOs\$($a.guid)" $c.apo } catch { Dire "  $(Nommer $a) : $($_.Exception.Message)" 'Red' }
    }
}

function Registre-Pareil($a, $present) {
    $c = Cible $a $present
    $fx = Lire-Valeurs "$AUDIO\$($a.famille)\$($a.guid)\FxProperties"
    foreach ($x in @(Sous-Cibles $a $present)) { if (-not (Pareil $x.valeurs (Lire-Valeurs $x.chemin))) { return $false } }
    return (Pareil $c.fx $fx) -and (Pareil $c.apo (Lire-Valeurs "$APO\Child APOs\$($a.guid)"))
}

function Rendre-Fichiers($s, $groupe) {
    $g = $s.$groupe
    if ($null -eq $g -or -not [IO.Directory]::Exists($g.dossier)) { return }
    foreach ($x in @($g.fichiers)) {
        $f = [IO.Path]::Combine($g.dossier, $x.nom)
        try {
            if ($x.sha256) {
                if ([IO.File]::Exists($f) -and (Empreinte $f) -eq $x.sha256) { continue }
                [IO.File]::Copy([IO.Path]::Combine($Dossier, $groupe, $x.nom), "$f.rendu", $true)
                if ([IO.File]::Exists($f)) { [IO.File]::Replace("$f.rendu", $f, [NullString]::Value) } else { [IO.File]::Move("$f.rendu", $f) }
            } elseif ([IO.File]::Exists($f)) { [IO.File]::Delete($f) }
        } catch { Dire "  $($x.nom) : $($_.Exception.Message)" 'Red' }
    }
    if ($groupe -eq 'reglages') {
        $noms = @($g.fichiers | ForEach-Object { $_.nom })
        foreach ($f in [IO.Directory]::GetFiles($g.dossier, '*.json')) { if ($noms -notcontains [IO.Path]::GetFileName($f)) { [IO.File]::Delete($f) } }
    }
}

function Fichiers-Differents($s, $groupe) {
    $g = $s.$groupe
    if ($null -eq $g) { return }
    if (-not [IO.Directory]::Exists($g.dossier)) { "dossier disparu : $($g.dossier)"; return }
    foreach ($x in @($g.fichiers)) {
        $f = [IO.Path]::Combine($g.dossier, $x.nom)
        $actuel = if ([IO.File]::Exists($f)) { Empreinte $f } else { $null }
        if ($actuel -ne $x.sha256) { $x.nom }
    }
}

function Onde-Ouvert {
    try { [Threading.Mutex]::OpenExisting($Verrou).Dispose(); return $true }
    catch [UnauthorizedAccessException] { return $true } catch { return $false }
}

function Fermer-Onde {
    if (-not (Onde-Ouvert)) { return }
    Dire "Fermeture de $Nom..."
    try { $e = [Threading.EventWaitHandle]::OpenExisting($Fermer); [void]$e.Set(); $e.Dispose() } catch { }
    $fin = (Get-Date).AddSeconds($Attente)
    while ((Onde-Ouvert) -and (Get-Date) -lt $fin) { Start-Sleep -Milliseconds 200 }
    if ((Onde-Ouvert) -and -not $RacineEssai) {
        Get-Process -Name $Nom -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 1
    }
    if (Onde-Ouvert) { Dire "$Nom ne répond pas : ferme-le, puis relance ce fichier si le résultat n'est pas identique." 'Yellow' }
}

function Demander-Registre {
    $a = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Registre -Dossier `"$Dossier`""
    Dire 'Windows va demander ton accord pour remettre les réglages audio.'
    try {
        $p = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList $a -Verb RunAs -Wait -PassThru -WindowStyle Hidden
        if ($p.ExitCode) { Dire "Le service audio n'a pas redémarré : redémarre le PC." 'Yellow' }
    } catch { Dire "Accord refusé : les réglages audio de Windows n'ont pas été remis." 'Red' }
}

$code = 1
try {
    $Dossier = [IO.Path]::GetFullPath($Dossier)
    if ($Sauver) {
        if ([IO.File]::Exists([IO.Path]::Combine($Dossier, 'sauvegarde.json'))) { throw 'Il y a déjà une sauvegarde ici : elle ne sera pas remplacée.' }
        $liste = @()
        if ($Sortie) { $liste += @{ famille = 'Render'; guid = $Sortie } }
        if ($Micro) { $liste += @{ famille = 'Capture'; guid = $Micro } }
        foreach ($a in $liste) { if ($a.guid -notmatch $GUID) { throw "Identifiant refusé : $($a.guid)" } }
        Sauver-Etat $Dossier $liste $Reglages
        [void](Lire-Sauvegarde $Dossier)
        $code = 0
    } elseif ($Registre) {
        Rendre-Registre (Lire-Sauvegarde $Dossier)
        if (-not $RacineEssai) { Restart-Service -Name Audiosrv -Force }
        $code = 0
    } else {
        $s = Lire-Sauvegarde $Dossier
        Dire "Rendre le son : retour à l'état du $($s.date)." 'White'
        Dire "Les réglages actuels sont copiés avant, puis remplacés. Le son se coupe quelques secondes."
        if (-not $Oui -and (Read-Host 'Tape O puis Entrée pour continuer') -notmatch '^[oO]') { Dire 'Rien n''a été changé.'; exit 3 }
        Fermer-Onde
        $avant = [IO.Path]::Combine($Dossier, 'avant-' + (Get-Date).ToString('yyyyMMdd-HHmmss-fff'))
        $dr = if ($s.reglages -and -not $SansReglages) { $s.reglages.dossier }
        Sauver-Etat $avant @($s.appareils | Where-Object { Existe $_ }) $dr
        $present = Apo-Present
        $groupes = @()
        if ($present) { $groupes = @('config'); if (-not $SansReglages) { $groupes += 'reglages' } }
        else { Dire "Equalizer APO n'est plus installé : seuls les effets d'origine de Windows sont remis. Sa config et les réglages enregistrés restent dans la sauvegarde." 'White' }
        foreach ($g in $groupes) { Rendre-Fichiers $s $g }
        $la = @($s.appareils | Where-Object { Existe $_ })
        if ($RacineEssai) { Rendre-Registre $s }
        elseif ($la.Count) { Demander-Registre }  # même sans différence : redémarre aussi le service audio
        # Contrôle : tout est relu, rien n'est supposé.
        $faux = 0
        foreach ($a in @($s.appareils)) {
            if (-not (Existe $a)) { $faux++; Dire "$(Nommer $a) : n'existe plus sous cet identifiant, rien n'a été écrit." 'Yellow' }
            elseif (Registre-Pareil $a $present) { Dire "$(Nommer $a) : $(if ($present) { 'identique' } else { 'effets d''origine de Windows remis' })." 'Green' }
            else { $faux++; Dire "$(Nommer $a) : DIFFÉRENT." 'Red' }
        }
        foreach ($g in $groupes) {
            if ($null -eq $s.$g) { continue }
            $titre = if ($g -eq 'config') { "Config d'Equalizer APO" } else { "Réglages de $Nom" }
            $d = @(Fichiers-Differents $s $g)
            if ($d.Count) { $faux++; Dire "$titre : DIFFÉRENT ($($d -join ', '))." 'Red' } else { Dire "$titre : identique." 'Green' }
        }
        Dire "État d'avant ce retour, gardé dans : $avant"
        if ($faux) { $code = 2; Dire "Tout n'a pas pu être remis. Si le son manque encore, redémarre le PC." 'Yellow' }
        elseif ($present) { $code = 0; Dire 'Terminé : tout est revenu comme avant.' 'Green' }
        else { $code = 0; Dire "Terminé : le son est celui de Windows, sans égaliseur." 'Green' }
        [IO.File]::WriteAllLines([IO.Path]::Combine($Dossier, 'dernier-resultat.txt'), [string[]]$script:lignes)
    }
} catch {
    Dire "Arrêt : $($_.Exception.Message)" 'Red'
    if ($Registre) { $code = 1 }
}
exit $code
