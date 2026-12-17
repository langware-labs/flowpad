"""Shipped block: does a deployment work here. The implementation is the SDK's (flow_sdk/builtin/deployment_check.py)."""

from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue


async def call(input, *, context) -> ReturnedValue:
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.builtin.deployment_check import check

    deployment = await Deployment.get_by_id(input.deployment)
    if deployment is None:
        return ReturnedValue.not_found(f"no deployment {input.deployment!r}")
    return ReturnedValue.satisfied(value=await check(deployment, input.before))
