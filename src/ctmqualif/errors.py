"""Exceptions du projet ctm-qualif.

Toutes les exceptions « métier » du projet héritent de `QualifError` (CLAUDE.md §8).
Cela permet à la CLI d'attraper une seule famille d'erreurs et de les afficher proprement
(sans traceback sauf en mode verbeux), tout en laissant remonter les vraies erreurs de
programmation (bugs) avec leur trace complète.

Utilisé par : tous les modules. Intervient à toutes les étapes du pipeline.
"""

from __future__ import annotations


class QualifError(Exception):
    """Classe de base de toutes les erreurs attendues de ctm-qualif.

    Attraper `QualifError` dans la CLI suffit pour distinguer une erreur « normale »
    (config invalide, CTM qui répond mal…) d'un bug du programme.
    """


class ConfigError(QualifError):
    """Erreur de configuration : YAML invalide, champ manquant, secret absent.

    Levée pendant le chargement de `lab.yaml`, d'un scénario ou des secrets, donc
    toujours AVANT le moindre appel réseau (critère d'acceptation de la phase 1).
    """


class CTMApiError(QualifError):
    """Erreur renvoyée par l'API REST du CTM (code HTTP d'erreur).

    Attributs:
        status_code: Code HTTP retourné (ex. 404, 401, 500).
        method: Méthode HTTP de la requête fautive (ex. "GET").
        path: Chemin de l'endpoint appelé (ex. "/api/v1/usermgmt/users").
        message: Message d'erreur extrait du corps de la réponse (ou texte par défaut).

    Exemple:
        raise CTMApiError(404, "GET", "/api/v1/usermgmt/users/42", "user not found")
    """

    def __init__(self, status_code: int, method: str, path: str, message: str) -> None:
        """Construit l'erreur et pré-formate un message lisible pour l'utilisateur.

        Args:
            status_code: Code HTTP retourné par le CTM.
            method: Méthode HTTP de la requête.
            path: Chemin de l'endpoint appelé.
            message: Message d'erreur extrait de la réponse.
        """
        # On conserve les champs bruts pour permettre un traitement fin en amont
        # (ex. le cas d'usage peut tester `err.status_code == 404`).
        self.status_code = status_code
        self.method = method
        self.path = path
        self.message = message
        # Message composé une fois pour toutes, affiché tel quel par la CLI.
        super().__init__(f"{method} {path} → HTTP {status_code} : {message}")


class UseCaseError(QualifError):
    """Erreur métier dans un cas d'usage (ex. l'objet à créer existe déjà).

    À distinguer d'un simple contrôle en échec : un contrôle KO n'est PAS une exception,
    il renvoie un `CheckResult(ok=False)` (CLAUDE.md §4). `UseCaseError` signale au contraire
    qu'on ne peut pas poursuivre (ex. collision de nom au moment du seed).
    """
