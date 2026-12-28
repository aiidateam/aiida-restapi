"""REST API comment service."""

from __future__ import annotations

import typing as t

from aiida import orm

from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.models.comment import CreateComment, MutableCommentFields

from .entity import EntityService
from .node import NodeService
from .user import UserService


class CommentService(EntityService[orm.Comment, orm.Comment.ReadModel]):
    """Service for managing AiiDA node comments."""

    def __init__(self) -> None:
        super().__init__(orm.Comment)

    def create(self, model: CreateComment) -> dict[str, t.Any]:
        """Create a node comment attributed to the profile's default user.

        :param model: The node identifier and comment content.
        :type model: CreateComment
        :return: The serialized comment.
        :rtype: dict[str, t.Any]
        :raises NotExistent: If the node or default user does not exist.
        """
        node = NodeService().load_one(model.node)
        user = UserService().load_default_user()
        return node.base.comments.add(model.content, user=user).serialize(minimal=True)

    def update(self, identifier: EntityIdentifier, fields: MutableCommentFields) -> dict[str, t.Any]:
        """Update a comment's content.

        :param identifier: Comment PK or UUID.
        :type identifier: EntityIdentifier
        :param fields: The new content.
        :type fields: MutableCommentFields
        :return: The serialized comment.
        :rtype: dict[str, t.Any]
        """
        comment = self.load_one(identifier)
        comment.set_content(fields.content)
        return comment.serialize(minimal=True)

    def delete(self, identifier: EntityIdentifier) -> None:
        """Delete a comment by PK or UUID.

        :param identifier: Comment PK or UUID.
        :type identifier: EntityIdentifier
        """
        comment = self.load_one(identifier)
        if comment.pk is None:
            raise ValueError('Cannot delete an unstored comment.')
        orm.Comment.collection.delete(comment.pk)
