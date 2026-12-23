# Stage construction changes until run validation

Construction tools stage their changes for the current run. The runtime validates the outcome and publishes verified changes, giving the worker a single completion result and keeping interrupted tool runs from leaving partially applied graph updates. The worker depends on that outcome and the runtime owns tool dispatch.
