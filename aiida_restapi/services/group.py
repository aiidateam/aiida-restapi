"""REST API group service."""

from __future__ import annotations

import typing as t

from aiida import orm
from aiida.common.exceptions import IntegrityError, UniquenessError
from aiida.manage import get_manager

from aiida_restapi.common.exceptions import GroupConflict, InvalidRequestError
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.models.group import MutableGroupFields
from aiida_restapi.services.entity import EntityService
from aiida_restapi.services.node import NodeService
from aiida_restapi.services.user import UserService

_node_service = NodeService()
_user_service = UserService()


class GroupService(EntityService[orm.Group, orm.Group.ReadModel]):
    """Service for managing AiiDA groups."""

    def __init__(self) -> None:
        super().__init__(orm.Group)

    def add_nodes(self, group: orm.Group, identifiers: list[EntityIdentifier]) -> dict[str, list[str]]:
        """Add stored nodes to a group, ignoring existing membership.

        :param group: The group to modify.
        :type group: orm.Group
        :param identifiers: Node PKs or UUIDs.
        :type identifiers: list[EntityIdentifier]
        :return: UUIDs added and already present.
        :rtype: dict[str, list[str]]
        :raises NotExistent: If a requested node does not exist.
        """
        nodes = _load_nodes(identifiers)
        with get_manager().get_profile_storage().transaction():
            existing = _members(group, nodes)
            group.add_nodes(nodes)
        return {
            'added': [node.uuid for node in nodes if node.uuid not in existing],
            'already_present': [node.uuid for node in nodes if node.uuid in existing],
        }

    def remove_nodes(
        self, group: orm.Group, identifiers: list[EntityIdentifier], all_nodes: bool
    ) -> dict[str, list[str]]:
        """Remove selected nodes or all membership from a group.

        :param group: The group to modify.
        :type group: orm.Group
        :param identifiers: Node PKs or UUIDs, unless all nodes are selected.
        :type identifiers: list[EntityIdentifier]
        :param all_nodes: Whether to remove every member.
        :type all_nodes: bool
        :return: UUIDs removed and absent from the group.
        :rtype: dict[str, list[str]]
        :raises NotExistent: If a requested node does not exist.
        :raises InvalidRequestError: If none of the explicitly selected nodes are members.
        """
        with get_manager().get_profile_storage().transaction():
            nodes = list(group.nodes) if all_nodes else _load_nodes(identifiers)
            existing = _members(group, nodes)
            if nodes and not existing and not all_nodes:
                raise InvalidRequestError('None of the specified nodes are in the group.')
            selected = [node for node in nodes if node.uuid in existing]
            group.remove_nodes(selected)
        return {
            'removed': [node.uuid for node in selected],
            'absent': [node.uuid for node in nodes if node.uuid not in existing],
        }

    def move_nodes(
        self,
        source: orm.Group,
        target_identifier: EntityIdentifier,
        identifiers: list[EntityIdentifier],
        all_nodes: bool,
    ) -> dict[str, list[str]]:
        """Move source members to another group atomically.

        :param source: The source group.
        :type source: orm.Group
        :param target_identifier: Destination group PK or UUID.
        :type target_identifier: EntityIdentifier
        :param identifiers: Node PKs or UUIDs, unless all nodes are selected.
        :type identifiers: list[EntityIdentifier]
        :param all_nodes: Whether to move every source member.
        :type all_nodes: bool
        :return: UUIDs moved, absent from the source, and already in the destination.
        :rtype: dict[str, list[str]]
        :raises NotExistent: If a requested group or node does not exist.
        :raises InvalidRequestError: If both groups are the same or no selected node is a source member.
        """
        target = self.load_one(target_identifier)
        if source.pk == target.pk:
            raise InvalidRequestError('Source and target groups must be different.')

        with get_manager().get_profile_storage().transaction():
            nodes = list(source.nodes) if all_nodes else _load_nodes(identifiers)
            source_members = _members(source, nodes)
            if nodes and not source_members and not all_nodes:
                raise InvalidRequestError('None of the specified nodes are in the source group.')
            selected = [node for node in nodes if node.uuid in source_members]
            target_members = _members(target, selected)
            source.remove_nodes(selected)
            target.add_nodes(selected)
        return {
            'moved': [node.uuid for node in selected],
            'absent': [node.uuid for node in nodes if node.uuid not in source_members],
            'already_present': [node.uuid for node in selected if node.uuid in target_members],
        }

    def copy(self, group: orm.Group, label: str) -> dict[str, t.Any]:
        """Copy group membership to a new or existing group, as in the CLI.

        :param group: The source group.
        :type group: orm.Group
        :param label: Destination group label.
        :type label: str
        :return: The serialized destination group.
        :rtype: dict[str, t.Any]
        :raises InvalidRequestError: If the label is blank.
        :raises GroupConflict: If the destination cannot be created due to a conflicting label.
        """
        if not label.strip():
            raise InvalidRequestError('Group label cannot be blank.')
        try:
            with get_manager().get_profile_storage().transaction():
                destination, _ = orm.Group.collection.get_or_create(label=label, user=_user_service.load_default_user())
                destination.add_nodes(list(group.nodes))
        except (IntegrityError, UniquenessError) as exception:
            raise GroupConflict('A group with this label already exists.') from exception
        return destination.serialize(minimal=True)

    def update(self, group: orm.Group, fields: MutableGroupFields) -> dict[str, t.Any]:
        """Update group fields and merge extras atomically.

        :param group: The group to modify.
        :type group: orm.Group
        :param fields: Mutable fields to update.
        :type fields: MutableGroupFields
        :return: The serialized group.
        :rtype: dict[str, t.Any]
        :raises InvalidRequestError: If the label is blank.
        :raises GroupConflict: If another group of the same type has the label.
        """
        if 'label' in fields and not fields['label'].strip():
            raise InvalidRequestError('Group label cannot be blank.')
        try:
            with get_manager().get_profile_storage().transaction():
                if 'label' in fields:
                    group.label = fields['label']
                if 'description' in fields:
                    group.description = fields['description']
                if 'extras' in fields:
                    group.base.extras.set_many(fields['extras'])
        except (IntegrityError, UniquenessError) as exception:
            raise GroupConflict('A group of this type with this label already exists.') from exception
        return group.serialize(minimal=True)

    def delete(self, group: orm.Group) -> None:
        """Delete the group without deleting its nodes.

        :param group: The stored group to delete.
        :type group: orm.Group
        :raises InvalidRequestError: If the group is not stored.
        """
        if group.pk is None:
            raise InvalidRequestError('Cannot delete an unstored group.')
        orm.Group.collection.delete(group.pk)


def _load_nodes(identifiers: list[EntityIdentifier]) -> list[orm.Node]:
    """Load each requested node once, preserving input order.

    :param identifiers: Node PKs or UUIDs.
    :type identifiers: list[EntityIdentifier]
    :return: The unique stored nodes in input order.
    :rtype: list[orm.Node]
    :raises NotExistent: If a requested node does not exist.
    """
    nodes = [_node_service.load_one(identifier) for identifier in identifiers]
    return list({node.uuid: node for node in nodes}.values())


def _members(group: orm.Group, nodes: list[orm.Node]) -> set[str]:
    """Return UUIDs of the supplied nodes that belong to the group.

    :param group: The group to inspect.
    :type group: orm.Group
    :param nodes: The nodes to check for membership.
    :type nodes: list[orm.Node]
    :return: UUIDs of the supplied nodes that are members.
    :rtype: set[str]
    """
    if not nodes:
        return set()
    result = (
        orm.QueryBuilder()
        .append(orm.Group, filters={'id': group.pk}, tag='group')
        .append(orm.Node, with_group='group', filters={'id': {'in': [node.pk for node in nodes]}}, project='uuid')
        .all(flat=True)
    )
    return {str(uuid) for uuid in result}
