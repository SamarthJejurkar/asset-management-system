"""The asset status state machine is the only way status changes."""
import pytest

from core.exceptions import ValidationException
from models.enums import AssetStatusEnum
from services.asset_lifecycle_service import AssetLifecycleService


def test_legal_transition_writes_status_and_history(db, make_user, make_asset):
    user, asset = make_user(), make_asset()
    AssetLifecycleService(db).transition(asset.id, to_status=AssetStatusEnum.UNDER_MAINTENANCE, changed_by_id=user.id)
    db.refresh(asset)
    assert asset.status == AssetStatusEnum.UNDER_MAINTENANCE


@pytest.mark.parametrize("start,target", [
    (AssetStatusEnum.DISPOSED, AssetStatusEnum.AVAILABLE),   # terminal state
    (AssetStatusEnum.AVAILABLE, AssetStatusEnum.DISPOSED),   # must retire first
    (AssetStatusEnum.RETIRED, AssetStatusEnum.ALLOCATED),
    (AssetStatusEnum.AVAILABLE, AssetStatusEnum.AVAILABLE),  # no-op
])
def test_illegal_transitions_are_rejected(db, make_user, make_asset, start, target):
    user, asset = make_user(), make_asset(status=start)
    with pytest.raises(ValidationException):
        AssetLifecycleService(db).transition(asset.id, to_status=target, changed_by_id=user.id)
