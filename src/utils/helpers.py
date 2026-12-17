import functools
import time
import streamlit as st


def timer(func):
    @functools.wraps(func)
    def wrapper_timer(*args, **kwargs):
        tic = time.perf_counter()
        value = func(*args, **kwargs)
        toc = time.perf_counter()
        elapsed_time = toc - tic
        print(f"Elapsed time {func.__name__}: {elapsed_time:0.4f} seconds")
        return value

    return wrapper_timer


def add(seeds, uri, label):
    seeds[uri] = label


def remove(seeds, uri):
    seeds.pop(uri, None)
    st.session_state.added_uris.discard(uri)


def run(seeds):
    st.session_state["run_seeds"] = tuple(sorted(seeds))


def toggle(seeds, uri, label):
    if uri in st.session_state.added_uris:
        remove(seeds, uri)
    else:
        add(seeds, uri, label)
        st.session_state.added_uris.add(uri)
