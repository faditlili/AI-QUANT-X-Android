package com.aiquantx.network

import android.content.Context
import android.net.*
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow

data class NetworkState(val connected: Boolean, val transports: Set<String>)
class NetworkMonitor(context: Context) {
    private val manager = context.getSystemService(ConnectivityManager::class.java)
    fun observe(): Flow<NetworkState> = callbackFlow {
        fun snapshot() {
            val network = manager.activeNetwork
            val caps = network?.let(manager::getNetworkCapabilities)
            val transports = buildSet {
                if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true) add("Wi-Fi")
                if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true) add("Mobile data")
                if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true) add("Ethernet")
            }
            trySend(NetworkState(caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true, transports))
        }
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = snapshot()
            override fun onLost(network: Network) = snapshot()
            override fun onCapabilitiesChanged(network: Network, networkCapabilities: NetworkCapabilities) = snapshot()
        }
        manager.registerDefaultNetworkCallback(callback)
        snapshot()
        awaitClose { manager.unregisterNetworkCallback(callback) }
    }
}
