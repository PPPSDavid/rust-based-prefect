"""Trusted local fixtures. Only the isolated Prefect worker imports this module."""

from prefect import flow, task, unmapped


@task(name="operation", task_run_name="{site}")
def step(x, site):
    return x


@task(name="operation", task_run_name="{site}")
def other(x, site):
    return x


@task(task_run_name="{site}")
def combine(x, y, site):
    return x + y


@flow
def chain():
    a = step.submit(1, site="first")
    return step.submit(a, site="second", wait_for=[a])


@flow
def diamond():
    a = step.submit(1, site="root")
    left = step.submit(a, site="left")
    right = other.submit(a, site="right")
    return combine.submit(left, right, site="join")


@flow
def barrier():
    a = step.submit(1, site="before")
    return other.submit(2, site="after", wait_for=[a])


@flow
def empty():
    step.map([], site="empty")
    return step.submit(1, site="single")


@flow
def mapped():
    a = step.map([1, 2, 3], site="start")
    b = other.map(a, site="finish")
    return step.submit(b, site="collect")


@flow
def zipped():
    return combine.map([1, 2], [3, 4], site="zip")


@flow
def shared():
    return combine.map([[1], [2]], unmapped([3, 4, 5]), site="shared")


@flow
def repeated():
    for i in range(3):
        step.map([i, i], site="batch")


def stage(x):
    return other.submit(x, site="helper")


@flow
def helper():
    a = step.submit(1, site="initial")
    return stage(a)


@flow
def conditional(flag):
    if flag:
        step.map(range(3), site="selected")
    else:
        step.submit(0, site="fallback")


@flow
def parameterized(items):
    return step.map(items, site="unknown")


@flow
def carried():
    x = step.submit(0, site="seed")
    for _ in range(3):
        x = step.submit(x, site="loop")
    return x


@flow
def same_definition():
    a = step.submit(1, site="one")
    b = step.submit(2, site="two")
    c = step.submit(3, site="three")
    return a, b, c, step.map([1, 2, 3], site="many")


@flow
def accumulation():
    # Local analogue of the page accumulator in run_api_sourced_etl.
    pages = []
    for page in range(3):
        pages.append(step.submit(page, site="page"))
    return other.submit(pages, site="table")


@task(task_run_name="{site}")
def records(site):
    yield 1


@flow
def unconsumed():
    records(site="lazy")
    return 42
