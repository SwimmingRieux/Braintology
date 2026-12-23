import argparse
from contextlib import ExitStack
import os
from pathlib import Path

from .construction import ConstructionAgent
from .demo import seed_demo
from .diary import Diary
from .embedding import EmbeddingConfiguration, EmbeddingIndexer, EmbeddingLifecycle
from .generation import generation_from_environment
from .graph import ArcadeGraph, GraphUnavailable
from .ingestion import ConstructionWorker
from .recall import AnswerAgent
from .retrieval import MemoryRetrieval
from .web import create_server


def main():
    parser = argparse.ArgumentParser(description="Run the Braintology writing workspace.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--database", type=Path, default=os.environ.get("BRAINTOLOGY_DATABASE", ".braintology/diary.sqlite3"))
    parser.add_argument("--demo", action="store_true", help="Add the synthetic Orchard handoff to the configured diary.")
    args = parser.parse_args()

    diary = Diary(args.database)
    graph = ArcadeGraph.from_environment()
    answer_agent = None
    worker = None
    indexer = None
    if args.demo and graph is None:
        parser.error("--demo requires a configured ArcadeDB database (BRAINTOLOGY_ARCADE_URL).")
    if graph is not None:
        try:
            generation = generation_from_environment()
            graph.initialize()
            embedding_config, key = EmbeddingConfiguration.from_environment()
            lifecycle = EmbeddingLifecycle(
                graph, embedding_config, key, previous_key=os.environ.get("BRAINTOLOGY_PREVIOUS_EMBEDDING_API_KEY", ""),
            )
            lifecycle.initialize()
            if args.demo:
                seeded = seed_demo(diary, graph)
                print(f'Synthetic diary question: {seeded["question"]}', flush=True)
        except GraphUnavailable as error:
            parser.exit(1, f"{error}\nCheck the ArcadeDB connection and database configuration.\n")
        except ValueError as error:
            parser.error(str(error))
        indexer = EmbeddingIndexer(lifecycle)
        retrieval = MemoryRetrieval(graph, embedding_pair=lifecycle.active_pair)
        answer_agent = AnswerAgent(retrieval, generation)
        try:
            worker = ConstructionWorker.from_environment(diary, ConstructionAgent.from_environment(graph, generation))
        except ValueError as error:
            parser.error(str(error))

    with ExitStack() as stack:
        server = stack.enter_context(create_server(
            diary, args.host, args.port, answer_agent=answer_agent, graph=graph,
        ))
        if indexer is not None:
            stack.enter_context(indexer)
        if worker is not None:
            stack.enter_context(worker.background())
        print(f"Braintology is available at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
