import { Badge, useToast } from "@apuris/ui";
import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from "react";

import { errorMessage } from "../../lib/forms";
import { cx } from "../../lib/cx";
import {
  childrenOf,
  LEVEL_NAMES,
  sourceLabel,
  useNodeMove,
  useNodeUpdate,
  type TreeNode,
} from "./data";
import styles from "./Tree.module.css";

interface TreeViewProps {
  versionId: string;
  nodes: TreeNode[];
  editable: boolean;
  selectedId: string | null;
  onSelect: (id: string) => void;
  departmentName: (id: string | null | undefined) => string | null;
}

/**
 * The tree as nested lists of rows. Every action has a keyboard path: rows are buttons,
 * expand/collapse is a disclosure button, and "Move up" / "Move down" (plus "Move into"
 * in the side panel) are the alternative to drag and drop.
 */
export function TreeView(props: TreeViewProps) {
  const [expanded, setExpanded] = useState<Set<string>>(
    () => new Set(props.nodes.filter((n) => n.depth === 1).map((n) => n.id)),
  );
  const [dragging, setDragging] = useState<TreeNode | null>(null);
  const toggle = (id: string) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const allIds = props.nodes.filter((n) => n.depth < 3).map((n) => n.id);
  return (
    <div className={styles.treeWrap}>
      <div className={styles.treeTools}>
        <button
          type="button"
          className={styles.linkButton}
          onClick={() => setExpanded(new Set(allIds))}
        >
          Expand all
        </button>
        <button type="button" className={styles.linkButton} onClick={() => setExpanded(new Set())}>
          Collapse all
        </button>
      </div>
      <Level
        {...props}
        parentId={null}
        expanded={expanded}
        toggle={toggle}
        dragging={dragging}
        setDragging={setDragging}
      />
    </div>
  );
}

interface LevelProps extends TreeViewProps {
  parentId: string | null;
  expanded: Set<string>;
  toggle: (id: string) => void;
  dragging: TreeNode | null;
  setDragging: (node: TreeNode | null) => void;
}

function Level(props: LevelProps) {
  const items = childrenOf(props.nodes, props.parentId);
  if (items.length === 0) return null;
  return (
    <ul className={styles.level}>
      {items.map((node, index) => (
        <li key={node.id}>
          <Row {...props} node={node} index={index} count={items.length} />
          {node.depth < 3 && props.expanded.has(node.id) && <Level {...props} parentId={node.id} />}
        </li>
      ))}
    </ul>
  );
}

function Row({
  node,
  index,
  count,
  versionId,
  editable,
  selectedId,
  onSelect,
  departmentName,
  expanded,
  toggle,
  dragging,
  setDragging,
}: LevelProps & { node: TreeNode; index: number; count: number }) {
  const toast = useToast();
  const update = useNodeUpdate(versionId);
  const move = useNodeMove(versionId);
  const [renaming, setRenaming] = useState(false);
  const renameRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (renaming) renameRef.current?.select();
  }, [renaming]);
  const [title, setTitle] = useState(node.title);
  const [dropHint, setDropHint] = useState<"before" | "into" | null>(null);
  const isOpen = expanded.has(node.id);
  const source = sourceLabel(node.source);
  const fail = (what: string) => (error: unknown) =>
    toast.push({ title: what, description: errorMessage(error), tone: "crit" });

  const saveTitle = () => {
    setRenaming(false);
    const trimmed = title.trim();
    if (!trimmed || trimmed === node.title) {
      setTitle(node.title);
      return;
    }
    update.mutate({ id: node.id, body: { title: trimmed } }, { onError: fail("Couldn't rename") });
  };
  const onRenameKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") saveTitle();
    if (event.key === "Escape") {
      setTitle(node.title);
      setRenaming(false);
    }
  };
  const shift = (delta: number) =>
    move.mutate(
      { id: node.id, parentId: node.parent_id ?? null, position: index + delta },
      { onError: fail("Couldn't move") },
    );

  // Drag and drop: drop on a row of the same level to go before it, or on a row one
  // level up to go inside it (at the end).
  const dropMode = (target: TreeNode): "before" | "into" | null => {
    if (!dragging || dragging.id === target.id) return null;
    if (target.depth === dragging.depth) return "before";
    if (target.depth === dragging.depth - 1 && target.id !== dragging.parent_id) return "into";
    return null;
  };
  const onDragOver = (event: DragEvent) => {
    const mode = dropMode(node);
    if (!mode) return;
    event.preventDefault();
    setDropHint(mode);
  };
  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    const mode = dropMode(node);
    setDropHint(null);
    if (!dragging || !mode) return;
    if (mode === "into") {
      move.mutate(
        { id: dragging.id, parentId: node.id, position: null },
        { onError: fail("Couldn't move") },
      );
    } else {
      move.mutate(
        { id: dragging.id, parentId: node.parent_id ?? null, position: index },
        { onError: fail("Couldn't move") },
      );
    }
    setDragging(null);
  };

  const team = node.depth === 3 ? departmentName(node.default_department_id) : null;
  return (
    // Drag and drop is a pointer shortcut; every move it does is also available from the
    // keyboard (Move up / Move down here, "Move into" in the side panel).
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div
      className={cx(
        styles.treeRow,
        styles[`depth${node.depth}`],
        selectedId === node.id && styles.selected,
        !node.is_active && styles.inactive,
        dropHint === "before" && styles.dropBefore,
        dropHint === "into" && styles.dropInto,
      )}
      draggable={editable && !renaming}
      onDragStart={() => setDragging(node)}
      onDragEnd={() => {
        setDragging(null);
        setDropHint(null);
      }}
      onDragOver={onDragOver}
      onDragLeave={() => setDropHint(null)}
      onDrop={onDrop}
      data-testid={`tree-row-${node.slug}`}
    >
      {node.depth < 3 ? (
        <button
          type="button"
          className={styles.disclosure}
          aria-expanded={isOpen}
          aria-label={`${isOpen ? "Collapse" : "Expand"} ${node.title}`}
          onClick={() => toggle(node.id)}
        >
          <span aria-hidden="true">{isOpen ? "▾" : "▸"}</span>
        </button>
      ) : (
        <span className={styles.disclosure} aria-hidden="true" />
      )}
      {renaming ? (
        <input
          className={styles.renameInput}
          value={title}
          aria-label={`Rename ${LEVEL_NAMES[node.depth]}`}
          maxLength={120}
          ref={renameRef}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={saveTitle}
          onKeyDown={onRenameKey}
        />
      ) : (
        <button
          type="button"
          className={styles.title}
          onClick={() => onSelect(node.id)}
          onDoubleClick={() => editable && setRenaming(true)}
          aria-current={selectedId === node.id ? "true" : undefined}
        >
          {node.title}
        </button>
      )}
      <span className={styles.meta}>
        <span className={styles.count} title="Historical tickets">
          {node.ticket_count.toLocaleString()}
        </span>
        <Badge tone={source.tone}>{source.label}</Badge>
        {node.needs_review && <Badge tone="warn">Needs review</Badge>}
        {node.depth === 3 && (
          <span className={styles.defaults}>
            {team ?? <em>No team</em>} · {node.default_priority ?? "—"}
          </span>
        )}
      </span>
      <span className={styles.actions}>
        {editable && !renaming && (
          <button
            type="button"
            className={styles.iconButton}
            aria-label={`Rename ${node.title}`}
            onClick={() => setRenaming(true)}
          >
            ✎
          </button>
        )}
        <label className={styles.activeToggle}>
          <input
            type="checkbox"
            checked={node.is_active}
            disabled={!editable || update.isPending}
            onChange={(e) =>
              update.mutate(
                { id: node.id, body: { is_active: e.target.checked } },
                { onError: fail("Couldn't change") },
              )
            }
          />
          <span className={styles.visuallyHidden}>Active: {node.title}</span>
          <span aria-hidden="true">Active</span>
        </label>
        {editable && (
          <>
            <button
              type="button"
              className={styles.iconButton}
              aria-label={`Move ${node.title} up`}
              disabled={index === 0 || move.isPending}
              onClick={() => shift(-1)}
            >
              ↑
            </button>
            <button
              type="button"
              className={styles.iconButton}
              aria-label={`Move ${node.title} down`}
              disabled={index === count - 1 || move.isPending}
              onClick={() => shift(1)}
            >
              ↓
            </button>
            <span className={styles.handle} aria-hidden="true" title="Drag to move">
              ⠿
            </span>
          </>
        )}
      </span>
    </div>
  );
}
