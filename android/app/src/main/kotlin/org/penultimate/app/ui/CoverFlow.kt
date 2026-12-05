package org.penultimate.app.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.snapping.SnapPosition
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sign

/**
 * Items in a row, the middle one flat and in front, the rest turned toward it
 * and stacked behind, as in a cover flow. A fling settles on an item; tapping
 * a side item brings it to the middle, tapping the middle one opens it.
 * [onCentre] hears which item is in the middle.
 */
@Composable
fun <T> CoverFlow(
    items: List<T>,
    key: (T) -> Any,
    itemWidth: Dp,
    onOpen: (T) -> Unit,
    modifier: Modifier = Modifier,
    state: LazyListState = rememberLazyListState(),
    onCentre: (Int) -> Unit = {},
    content: @Composable (T) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val haptics = LocalHapticFeedback.current
    val centre by remember(state) { derivedStateOf { centredIndex(state) } }
    val latestOnCentre by rememberUpdatedState(onCentre)
    // The first value goes out too: a caller coming back to a restored row starts from scratch.
    LaunchedEffect(state) {
        var first = true
        snapshotFlow { centre }.collect {
            if (!first) haptics.performHapticFeedback(HapticFeedbackType.SegmentTick)
            first = false
            latestOnCentre(it)
        }
    }
    BoxWithConstraints(modifier.fillMaxWidth()) {
        val side = ((maxWidth - itemWidth) / 2).coerceAtLeast(0.dp)
        LazyRow(
            state = state,
            flingBehavior = rememberSnapFlingBehavior(state, SnapPosition.Center),
            contentPadding = PaddingValues(horizontal = side),
            horizontalArrangement = Arrangement.spacedBy(GAP),
            modifier = Modifier.fillMaxWidth(),
        ) {
            itemsIndexed(items, key = { _, item -> key(item) }) { i, item ->
                Box(
                    Modifier.width(itemWidth)
                        .zIndex(-abs(i - centre).toFloat())
                        .graphicsLayer {
                            val d = distance(state, i)
                            val a = d.coerceIn(-1f, 1f)
                            // Seen from the middle: each side item turns its face toward it.
                            rotationY = a * TURN
                            cameraDistance = CAMERA
                            val shrink = 1f - SHRINK * abs(a)
                            scaleX = shrink
                            scaleY = shrink
                            val step = size.width + GAP.toPx()
                            val shown = sign(d) * (min(abs(d), 1f) * FIRST_STEP + max(0f, abs(d) - 1f) * NEXT_STEP) * size.width
                            translationX = shown - d * step
                        }
                        .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) {
                            if (i == centre) onOpen(item) else scope.launch { state.animateScrollToItem(i) }
                        },
                ) { content(item) }
            }
        }
    }
}

/** How far item [index] is from the middle, in items; far off when it isn't laid out. */
private fun distance(state: LazyListState, index: Int): Float {
    val info = state.layoutInfo
    val item = info.visibleItemsInfo.firstOrNull { it.index == index } ?: return if (index < state.firstVisibleItemIndex) -3f else 3f
    val middle = (info.viewportStartOffset + info.viewportEndOffset) / 2f
    val step = item.size + info.mainAxisItemSpacing
    return ((item.offset + item.size / 2f - middle) / max(1, step)).coerceIn(-3f, 3f)
}

private fun centredIndex(state: LazyListState): Int {
    val info = state.layoutInfo
    val middle = (info.viewportStartOffset + info.viewportEndOffset) / 2f
    return info.visibleItemsInfo.minByOrNull { abs(it.offset + it.size / 2f - middle) }?.index ?: 0
}

private val GAP = 12.dp
private const val TURN = 48f
private const val SHRINK = 0.16f
/** Far enough that the turn reads as depth, not as a wedge. */
private const val CAMERA = 14f
/** The first side item shows this share of an item's width beyond the middle one's centre... */
private const val FIRST_STEP = 0.66f
/** ...and each further one this much more. */
private const val NEXT_STEP = 0.3f
