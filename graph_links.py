from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Set


@dataclass(frozen=True)
class Edge:
    src_node_id: str
    src_port: str
    dst_node_id: str
    dst_port: str


class GraphLinks:
    """
    Единое место, где мы извлекаем связи из NodeGraphQt и строим:
    - список edges
    - зависимости для сортировки
    """

    def __init__(self, graph):
        self.graph = graph

    def nodes(self):
        return list(self.graph.all_nodes())

    def edges(self) -> List[Edge]:
        nodes = self.nodes()
        edges: List[Edge] = []

        for node in nodes:
            for dst_name, in_port in node.inputs().items():
                # NodeGraphQt: in_port.connected_ports() -> list of output ports
                for out_port in in_port.connected_ports():
                    src_node = out_port.node()
                    edges.append(
                        Edge(
                            src_node_id=src_node.id,
                            src_port=out_port.name(),
                            dst_node_id=node.id,
                            dst_port=dst_name,
                        )
                    )

        return edges

    def toposort(self) -> List:
        nodes = self.nodes()
        edges = self.edges()

        node_by_id = {n.id: n for n in nodes}
        deps: Dict[str, Set[str]] = {n.id: set() for n in nodes}
        outs: Dict[str, Set[str]] = {n.id: set() for n in nodes}

        for e in edges:
            deps[e.dst_node_id].add(e.src_node_id)
            outs[e.src_node_id].add(e.dst_node_id)

        ready = [nid for nid in deps if not deps[nid]]
        order = []

        while ready:
            nid = ready.pop()
            order.append(node_by_id[nid])
            for m in list(outs[nid]):
                deps[m].discard(nid)
                if not deps[m]:
                    ready.append(m)

        if len(order) != len(nodes):
            raise RuntimeError("В графе есть цикл или неразрешимые зависимости (DAG нарушен).")

        return order

    def toposort_by_position(self) -> List:
        """
        Топологическая сортировка с учётом позиции узлов на сетке.

        Порядок обработки:
        1. Среди готовых узлов (без неразрешённых зависимостей) первым берётся
           узел с наименьшим y_pos (выше на сетке).
        2. После обработки узла мы сразу проверяем его потомков — если потомок
           стал готов (все зависимости разрешены), он добавляется в стек ветви
           и обрабатывается следующим (depth-first по ветви).
        3. Узлы с несколькими входами (ансамбли и пр.) становятся готовы только
           после завершения ВСЕХ входных ветвей.
        """
        nodes = self.nodes()
        edges = self.edges()

        node_by_id = {n.id: n for n in nodes}
        deps: Dict[str, Set[str]] = {n.id: set() for n in nodes}
        outs: Dict[str, Set[str]] = {n.id: set() for n in nodes}

        for e in edges:
            deps[e.dst_node_id].add(e.src_node_id)
            outs[e.src_node_id].add(e.dst_node_id)

        def _y(nid: str) -> float:
            node = node_by_id.get(nid)
            if node is None:
                return 0.0
            try:
                return node.y_pos()
            except Exception:
                return 0.0

        # Начальные готовые узлы — сортируем по y_pos (верхние первые)
        ready_roots = sorted(
            [nid for nid in deps if not deps[nid]],
            key=_y,
        )

        order: List = []
        visited: Set[str] = set()

        def _process_branch(start_nid: str):
            """Обработка ветви depth-first от start_nid."""
            stack = [start_nid]
            while stack:
                nid = stack.pop()
                if nid in visited:
                    continue
                # Проверяем, что все зависимости разрешены
                if deps[nid]:
                    continue
                visited.add(nid)
                order.append(node_by_id[nid])

                # Собираем потомков, которые стали готовы
                newly_ready = []
                for m in outs[nid]:
                    deps[m].discard(nid)
                    if not deps[m] and m not in visited:
                        newly_ready.append(m)

                # Потомки сортируются по y_pos; добавляем в стек в обратном
                # порядке, чтобы верхний оказался на вершине стека
                newly_ready.sort(key=_y, reverse=True)
                stack.extend(newly_ready)

        for root_nid in ready_roots:
            if root_nid not in visited:
                _process_branch(root_nid)

        # Узлы, ставшие готовыми после обработки нескольких ветвей (ансамбли),
        # могли не попасть ни в одну ветвь — обрабатываем оставшиеся
        remaining = sorted(
            [nid for nid in node_by_id if nid not in visited and not deps[nid]],
            key=_y,
        )
        while remaining:
            for nid in remaining:
                _process_branch(nid)
            remaining = sorted(
                [nid for nid in node_by_id if nid not in visited and not deps[nid]],
                key=_y,
            )

        if len(order) != len(nodes):
            raise RuntimeError("В графе есть цикл или неразрешимые зависимости (DAG нарушен).")

        return order

    def collect_inputs(self, node, edges: List[Edge], artifacts: Dict[str, Dict]):
        inputs = {}
        for e in edges:
            if e.dst_node_id != node.id:
                continue
            src_out = artifacts.get(e.src_node_id)
            if src_out is None:
                raise RuntimeError(f"Узел {node.name()} получает данные от не выполненного узла.")
            inputs[e.dst_port] = src_out.get(e.src_port)
        return inputs