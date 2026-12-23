"""REST API user service."""

from aiida import orm
from aiida.common.exceptions import NotExistent
from aiida.manage.configuration import get_profile

from aiida_restapi.services.entity import EntityService


class UserService(EntityService[orm.User, orm.User.ReadModel]):
    """Service for managing AiiDA users."""

    def __init__(self) -> None:
        super().__init__(orm.User)

    def load_default_user(self) -> orm.User:
        """Load the profile's default user in the current ORM session.

        :return: The stored default user.
        :rtype: orm.User
        :raises NotExistent: If the active profile has no stored default user.
        """
        profile = get_profile()
        if profile is None or not profile.default_user_email:
            raise NotExistent('The active AiiDA profile has no default User.')
        try:
            return orm.User.collection.get(email=profile.default_user_email)
        except NotExistent as exception:
            raise NotExistent('The active AiiDA profile has no default User.') from exception
